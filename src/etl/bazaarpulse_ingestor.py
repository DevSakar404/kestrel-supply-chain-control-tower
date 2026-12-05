"""BazaarPulse competitor price scraper and SKU matcher."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
import json
import re
import sqlite3
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup
import httpx

from src.core.config import Settings
from src.core.db import DatabaseManager
from src.core.domain import normalize_city
from src.etl.base import BaseIngestor

_PRODUCT_PATH_RE = re.compile(r"/product/(\d+)\.html$")
_PACK_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(kg|g|gm|gms|ml|l|ltr|litre|litres)\b",
    re.IGNORECASE,
)
_MRP_RE = re.compile(r"MRP\s*(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"[\d,]+(?:\.\d+)?")

_PROMO_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*combo\s+", re.IGNORECASE),
    re.compile(r"^\s*pack\s+of\s+\d+\s+", re.IGNORECASE),
    re.compile(r"\(\s*new\s*\)", re.IGNORECASE),
    re.compile(r"\|\s*best\s+before.*$", re.IGNORECASE),
    re.compile(r"-\s*family\s+pack\b", re.IGNORECASE),
)

_ABBREVIATION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsel\.?(?=\s|$)", re.IGNORECASE), "select"),
    (re.compile(r"\binst\.?(?=\s|$)", re.IGNORECASE), "instant"),
    (re.compile(r"\bfrzn\.?(?=\s|$)", re.IGNORECASE), "frozen"),
    (re.compile(r"\bamritvalley\b", re.IGNORECASE), "amrit valley"),
)


def _normalize_pack_size(value: float | None, uom: str | None) -> tuple[float | None, str | None]:
    """Normalize weight/volume pack sizes to canonical base units (G or ML)."""
    if value is None or not uom:
        return None, None
    unit = uom.strip().upper()
    if unit == "KG":
        return round(float(value) * 1000.0, 3), "G"
    if unit in {"G", "GM", "GMS"}:
        return round(float(value), 3), "G"
    if unit in {"L", "LTR", "LITRE", "LITRES"}:
        return round(float(value) * 1000.0, 3), "ML"
    if unit == "ML":
        return round(float(value), 3), "ML"
    return round(float(value), 3), unit


def _parse_pack_text(text: str | None) -> tuple[float | None, str | None]:
    """Extract and normalize `(value, uom)` from a pack description string."""
    if not text:
        return None, None
    match = _PACK_RE.search(text)
    if not match:
        return None, None
    return _normalize_pack_size(float(match.group(1)), match.group(2))


def _normalize_product_title(title: str) -> str:
    """Strip promotional wrappers, expand abbreviations, and remove pack-size tokens."""
    cleaned = title.strip()
    for pattern in _PROMO_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    for pattern, replacement in _ABBREVIATION_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = _PACK_RE.sub(" ", cleaned)
    tokens = re.findall(r"[a-z0-9]+", cleaned.casefold())
    return " ".join(tokens)


def _parse_price_number(text: str | None) -> float | None:
    """Parse an INR price float from text containing currency labels or commas."""
    if not text:
        return None
    stripped = re.sub(r"(?:₹|Rs\.?|INR|incl\.?\s*taxes?)", " ", text, flags=re.IGNORECASE)
    match = _NUMBER_RE.search(stripped)
    if not match:
        return None
    return float(match.group(0).replace(",", ""))


def _parse_robots_disallow(robots_text: str) -> list[str]:
    """Extract disallowed path prefixes from robots.txt."""
    disallowed: list[str] = []
    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower().startswith("disallow:"):
            prefix = line.split(":", 1)[1].strip()
            if prefix:
                disallowed.append(prefix)
    return disallowed


def _extract_path(url_or_path: str) -> str:
    """Normalize a URL or relative path to a leading-slash path string."""
    parsed = urlparse(url_or_path.strip())
    path = parsed.path or "/"
    if not path.startswith("/"):
        path = f"/{path}"
    return path


class BazaarPulseIngestor(BaseIngestor):
    """Ingests competitor shelf prices from BazaarPulse and matches them to Kestrel SKUs."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self._db = DatabaseManager(self.settings.analytics_db_path)
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.Client(
                base_url=self.settings.bazaarpulse_url,
                timeout=self.settings.http_timeout_s,
            )
        )
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """Create BazaarPulse and SKU match tables in analytics.db if missing."""
        with self._db.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ext_bazaarpulse_prices (
                    listing_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT,
                    retailer TEXT,
                    city TEXT,
                    pack_text TEXT,
                    pack_size_value REAL,
                    pack_size_uom TEXT,
                    current_price_inr REAL,
                    mrp_inr REAL,
                    in_stock INTEGER NOT NULL DEFAULT 1,
                    price_history_json TEXT,
                    last_seen_date TEXT,
                    source_url TEXT,
                    ingested_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ext_sku_price_matches (
                    listing_id INTEGER PRIMARY KEY,
                    product_id INTEGER,
                    sku_code TEXT,
                    normalized_title TEXT NOT NULL,
                    match_score REAL NOT NULL,
                    matched_at TEXT NOT NULL
                );
                """
            )

    def is_cached(self) -> bool:
        """Return True when ext_bazaarpulse_prices already contains ingested rows."""
        try:
            with self._db.connection() as conn:
                row = conn.execute("SELECT COUNT(*) FROM ext_bazaarpulse_prices").fetchone()
                return bool(row and row[0] > 0)
        except sqlite3.OperationalError:
            return False

    def _safe_get(self, path: str) -> httpx.Response | None:
        """Fetch a path, returning None on HTTP errors or non-200 responses."""
        try:
            response = self._client.get(path)
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        return response

    def fetch(self) -> list[dict[str, Any]]:
        """Crawl BazaarPulse respecting robots.txt and uneven city pagination."""
        robots_resp = self._safe_get("/robots.txt")
        disallowed = _parse_robots_disallow(robots_resp.text) if robots_resp else []

        def is_allowed(path: str) -> bool:
            return not any(path.startswith(prefix) for prefix in disallowed)

        city_queue: deque[str] = deque()
        visited_city_pages: set[str] = set()
        product_urls: dict[int, str] = {}

        def register_link(href: str) -> None:
            path = _extract_path(href)
            if not is_allowed(path):
                return
            prod_match = _PRODUCT_PATH_RE.search(path)
            if prod_match:
                product_urls[int(prod_match.group(1))] = path
            elif path.startswith("/city/"):
                if path not in visited_city_pages:
                    city_queue.append(path)

        if is_allowed("/sitemap.txt"):
            sitemap_resp = self._safe_get("/sitemap.txt")
            if sitemap_resp is not None:
                for line in sitemap_resp.text.splitlines():
                    entry = line.strip()
                    if entry:
                        register_link(entry)

        if is_allowed("/index.html"):
            index_resp = self._safe_get("/index.html")
            if index_resp is not None:
                soup = BeautifulSoup(index_resp.text, "html.parser")
                for anchor in soup.find_all("a", href=True):
                    register_link(anchor["href"])

        while city_queue:
            page_path = city_queue.popleft()
            if page_path in visited_city_pages or not is_allowed(page_path):
                continue
            visited_city_pages.add(page_path)

            page_resp = self._safe_get(page_path)
            if page_resp is None:
                continue

            soup = BeautifulSoup(page_resp.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = _extract_path(anchor["href"])
                if not is_allowed(href):
                    continue
                prod_match = _PRODUCT_PATH_RE.search(href)
                if prod_match:
                    product_urls[int(prod_match.group(1))] = href

            for pager_link in soup.select(".pager a[href]"):
                next_path = _extract_path(pager_link["href"])
                if next_path not in visited_city_pages and is_allowed(next_path):
                    city_queue.append(next_path)

        raw_pages: list[dict[str, Any]] = []
        for listing_id in sorted(product_urls):
            path = product_urls[listing_id]
            if not is_allowed(path):
                continue
            prod_resp = self._safe_get(path)
            if prod_resp is None:
                continue
            raw_pages.append(
                {
                    "listing_id": listing_id,
                    "source_url": path,
                    "html": prod_resp.text,
                }
            )
        return raw_pages

    def _load_product_catalog(self) -> list[dict[str, Any]]:
        """Load dim_products rows and precompute normalized matching features."""
        try:
            with self._db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT product_id, sku_code, product_name, brand, category,
                           pack_size_value, pack_size_uom
                    FROM dim_products
                    """
                ).fetchall()
        except sqlite3.OperationalError:
            return []

        catalog: list[dict[str, Any]] = []
        for row in rows:
            norm_title = _normalize_product_title(row["product_name"] or "")
            tokens = set(norm_title.split())
            if row["brand"]:
                tokens.update(re.findall(r"[a-z0-9]+", str(row["brand"]).casefold()))
            pack_val, pack_uom = _normalize_pack_size(
                row["pack_size_value"], row["pack_size_uom"]
            )
            catalog.append(
                {
                    "product_id": int(row["product_id"]),
                    "sku_code": row["sku_code"],
                    "tokens": tokens,
                    "category": (row["category"] or "").strip().casefold(),
                    "pack_val": pack_val,
                    "pack_uom": pack_uom,
                }
            )
        return catalog

    @staticmethod
    def _score_candidate(
        listing_tokens: set[str],
        listing_category: str,
        listing_pack_val: float | None,
        listing_pack_uom: str | None,
        candidate: dict[str, Any],
    ) -> float:
        """Compute a 0.0..1.0 confidence score between a listing and a dim_products SKU."""
        cand_tokens: set[str] = candidate["tokens"]
        if not listing_tokens or not cand_tokens:
            token_score = 0.0
        else:
            intersection = len(listing_tokens & cand_tokens)
            union = len(listing_tokens | cand_tokens)
            token_score = intersection / union if union else 0.0

        category_score = (
            1.0
            if listing_category and candidate["category"] and listing_category == candidate["category"]
            else 0.0
        )

        if (
            listing_pack_val is not None
            and candidate["pack_val"] is not None
            and listing_pack_uom == candidate["pack_uom"]
        ):
            pack_score = 1.0 if abs(listing_pack_val - candidate["pack_val"]) < 1e-6 else 0.0
        else:
            pack_score = 0.0

        return round(0.65 * token_score + 0.15 * category_score + 0.20 * pack_score, 4)

    def _match_sku(
        self,
        title: str,
        category: str | None,
        pack_val: float | None,
        pack_uom: str | None,
        catalog: list[dict[str, Any]],
    ) -> tuple[int | None, str | None, str, float]:
        """Find the best matching SKU from dim_products (requiring score >= 0.50)."""
        norm_title = _normalize_product_title(title)
        listing_tokens = set(norm_title.split())
        listing_category = (category or "").strip().casefold()

        best_product_id: int | None = None
        best_sku_code: str | None = None
        best_score = 0.0

        for candidate in catalog:
            score = self._score_candidate(
                listing_tokens, listing_category, pack_val, pack_uom, candidate
            )
            if score > best_score:
                best_score = score
                best_product_id = candidate["product_id"]
                best_sku_code = candidate["sku_code"]

        if best_score < 0.50:
            return None, None, norm_title, best_score
        return best_product_id, best_sku_code, norm_title, best_score

    @staticmethod
    def _extract_current_price(soup: BeautifulSoup) -> float | None:
        """Extract current shelf price across all 4 city HTML markup conventions."""
        price_el = soup.select_one(".price")
        if price_el is not None:
            parsed = _parse_price_number(price_el.get_text(" ", strip=True))
            if parsed is not None:
                return parsed

        block_el = soup.select_one(".pricing-block[data-price-paise]")
        if block_el is not None:
            raw_paise = block_el.get("data-price-paise")
            if raw_paise is not None:
                return round(float(raw_paise) / 100.0, 2)

        amt_el = soup.select_one(".amt")
        if amt_el is not None:
            parsed = _parse_price_number(amt_el.get_text(" ", strip=True))
            if parsed is not None:
                return parsed

        selling_el = soup.select_one(".sellingPrice")
        if selling_el is not None:
            parsed = _parse_price_number(selling_el.get_text(" ", strip=True))
            if parsed is not None:
                return parsed

        return None

    @staticmethod
    def _extract_price_history(soup: BeautifulSoup) -> tuple[str, str | None]:
        """Parse observed price history table into JSON and return the latest date."""
        history: list[dict[str, Any]] = []
        table = soup.find("table")
        if table is not None:
            for row in table.find_all("tr"):
                cells = row.find_all("td")
                if len(cells) >= 2:
                    obs_date = cells[0].get_text(strip=True)
                    obs_price = _parse_price_number(cells[1].get_text(" ", strip=True))
                    if obs_date and obs_price is not None:
                        history.append({"date": obs_date, "price_inr": obs_price})
        last_seen = max((item["date"] for item in history), default=None)
        return json.dumps(history), last_seen

    def normalize(self, raw_payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Parse BazaarPulse product HTML pages and match listings against dim_products."""
        catalog = self._load_product_catalog()
        now_iso = datetime.now(UTC).isoformat()
        records: list[dict[str, Any]] = []

        for item in raw_payload:
            listing_id = int(item["listing_id"])
            soup = BeautifulSoup(item["html"], "html.parser")

            h2 = soup.find("h2")
            title = h2.get_text(strip=True) if h2 else ""

            category: str | None = None
            retailer: str | None = None
            raw_city: str | None = None
            pack_text: str | None = None
            mrp_inr: float | None = None
            in_stock = 1

            for p_muted in soup.select("p.muted"):
                text = p_muted.get_text(" ", strip=True)
                if "/" in text and category is None and "Retailer:" not in text:
                    segments = [seg.strip() for seg in text.split("/") if seg.strip()]
                    if segments:
                        category = segments[-1]
                if "Retailer:" in text or "City:" in text or "Pack:" in text:
                    for part in text.split("·"):
                        part_clean = part.strip()
                        lower = part_clean.lower()
                        if lower.startswith("retailer:"):
                            retailer = part_clean.split(":", 1)[1].strip()
                        elif lower.startswith("city:"):
                            raw_city = part_clean.split(":", 1)[1].strip()
                        elif lower.startswith("pack:"):
                            pack_text = part_clean.split(":", 1)[1].strip()
                if "mrp" in text.lower():
                    mrp_match = _MRP_RE.search(text)
                    if mrp_match:
                        mrp_inr = float(mrp_match.group(1).replace(",", ""))
                    if "out of stock" in text.lower():
                        in_stock = 0

            city = normalize_city(raw_city, self.settings.city_normalization_map)
            current_price_inr = self._extract_current_price(soup)
            price_history_json, last_seen_date = self._extract_price_history(soup)
            pack_val, pack_uom = _parse_pack_text(pack_text or title)

            product_id, sku_code, norm_title, match_score = self._match_sku(
                title, category, pack_val, pack_uom, catalog
            )

            records.append(
                {
                    "listing_id": listing_id,
                    "title": title,
                    "category": category,
                    "retailer": retailer,
                    "city": city,
                    "pack_text": pack_text,
                    "pack_size_value": pack_val,
                    "pack_size_uom": pack_uom,
                    "current_price_inr": current_price_inr,
                    "mrp_inr": mrp_inr,
                    "in_stock": in_stock,
                    "price_history_json": price_history_json,
                    "last_seen_date": last_seen_date,
                    "source_url": item["source_url"],
                    "ingested_at": now_iso,
                    "product_id": product_id,
                    "sku_code": sku_code,
                    "normalized_title": norm_title,
                    "match_score": match_score,
                }
            )

        return records

    def persist(self, records: list[dict[str, Any]]) -> int:
        """Persist normalized BazaarPulse prices and SKU matches into analytics.db."""
        self._ensure_schema()
        if not records:
            return 0

        with self._db.connection() as conn:
            conn.executemany(
                """
                INSERT INTO ext_bazaarpulse_prices (
                    listing_id, title, category, retailer, city, pack_text,
                    pack_size_value, pack_size_uom, current_price_inr, mrp_inr,
                    in_stock, price_history_json, last_seen_date, source_url, ingested_at
                ) VALUES (
                    :listing_id, :title, :category, :retailer, :city, :pack_text,
                    :pack_size_value, :pack_size_uom, :current_price_inr, :mrp_inr,
                    :in_stock, :price_history_json, :last_seen_date, :source_url, :ingested_at
                )
                ON CONFLICT(listing_id) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    retailer = excluded.retailer,
                    city = excluded.city,
                    pack_text = excluded.pack_text,
                    pack_size_value = excluded.pack_size_value,
                    pack_size_uom = excluded.pack_size_uom,
                    current_price_inr = excluded.current_price_inr,
                    mrp_inr = excluded.mrp_inr,
                    in_stock = excluded.in_stock,
                    price_history_json = excluded.price_history_json,
                    last_seen_date = excluded.last_seen_date,
                    source_url = excluded.source_url,
                    ingested_at = excluded.ingested_at
                """,
                records,
            )
            conn.executemany(
                """
                INSERT INTO ext_sku_price_matches (
                    listing_id, product_id, sku_code, normalized_title, match_score, matched_at
                ) VALUES (
                    :listing_id, :product_id, :sku_code, :normalized_title, :match_score, :ingested_at
                )
                ON CONFLICT(listing_id) DO UPDATE SET
                    product_id = excluded.product_id,
                    sku_code = excluded.sku_code,
                    normalized_title = excluded.normalized_title,
                    match_score = excluded.match_score,
                    matched_at = excluded.matched_at
                """,
                records,
            )
        return len(records)

    def run(self, force: bool = False) -> dict[str, Any]:
        """Execute Fetch -> Normalize -> Persist unless cached."""
        if not force and self.is_cached():
            return {"status": "cached", "listings": 0, "matched": 0}
        try:
            raw = self.fetch()
            records = self.normalize(raw)
            count = self.persist(records)
            matched = sum(1 for r in records if r.get("product_id") is not None)
            return {"status": "ingested", "listings": count, "matched": matched}
        finally:
            if self._owns_client:
                self._client.close()


if __name__ == "__main__":
    summary = BazaarPulseIngestor().run(force=False)
    print(json.dumps(summary, indent=2))
