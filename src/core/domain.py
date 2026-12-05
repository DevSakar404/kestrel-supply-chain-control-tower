"""Pure domain helper functions shared across ETL and service layers."""

from datetime import date

DEFAULT_CITY_MAP: dict[str, str] = {
    "Bangalore": "Bengaluru",
    "New Delhi": "Delhi",
    "Delhi NCR": "Delhi",
}
_CASE_UOMS: frozenset[str] = frozenset({"CASE", "CASES", "CS"})
_EACH_UOMS: frozenset[str] = frozenset({"EACH", "EACHES", "EA", "UNIT", "UNITS", "PCS"})


def compute_fy_label_and_quarter(
    date_str: str, fy_start_month: int = 4
) -> tuple[str, str, str]:
    """Compute financial year label, quarter, and YYYY-MM from an ISO date string.

    Args:
        date_str: ISO date or timestamp string (e.g. ``"2026-04-15"``).
        fy_start_month: 1-based month number starting the financial year (default 4).

    Returns:
        Tuple of ``(fy_label, fy_quarter, year_month)``, for example
        ``("FY26-27", "Q1", "2026-04")``.
    """
    if not 1 <= fy_start_month <= 12:
        raise ValueError(f"fy_start_month must be between 1 and 12, got {fy_start_month}")

    parsed_date = date.fromisoformat(date_str[:10])
    year = parsed_date.year
    month = parsed_date.month
    year_month = f"{year:04d}-{month:02d}"

    if fy_start_month == 1:
        fy_label = f"FY{year % 100:02d}"
    else:
        fy_start_year = year if month >= fy_start_month else year - 1
        fy_end_year = fy_start_year + 1
        fy_label = f"FY{fy_start_year % 100:02d}-{fy_end_year % 100:02d}"

    quarter_num = ((month - fy_start_month) % 12) // 3 + 1
    fy_quarter = f"Q{quarter_num}"
    return fy_label, fy_quarter, year_month


def normalize_city(
    city: str | None, mapping: dict[str, str] | None = None
) -> str:
    """Normalize a city name using the configured alias mapping.

    Args:
        city: Raw city name, or None.
        mapping: Optional mapping of alias -> canonical city name.

    Returns:
        Trimmed canonical city name, or ``""`` if input is None/blank.
    """
    if city is None:
        return ""

    cleaned = city.strip()
    if not cleaned:
        return ""

    active_map = mapping if mapping is not None else DEFAULT_CITY_MAP
    casefolded_map = {k.casefold(): v for k, v in active_map.items()}
    return casefolded_map.get(cleaned.casefold(), cleaned)


def convert_uom_to_cases_and_eaches(
    qty: float | None, qty_uom: str, case_pack: int | float
) -> tuple[float, float]:
    """Convert a quantity in CASE or EACH UOM into ``(cases, eaches)``.

    Args:
        qty: Quantity value, or None (treated as 0.0).
        qty_uom: Unit of measure (e.g. ``"CASE"`` or ``"EACH"``).
        case_pack: Number of eaches per case (must be > 0).

    Returns:
        Tuple of ``(cases, eaches)`` as floats.
    """
    if case_pack <= 0:
        raise ValueError(f"case_pack must be positive, got {case_pack}")

    if qty is None:
        return 0.0, 0.0

    uom = qty_uom.strip().upper()
    qty_val = float(qty)
    pack_val = float(case_pack)

    if uom in _CASE_UOMS:
        return qty_val, qty_val * pack_val
    if uom in _EACH_UOMS:
        return qty_val / pack_val, qty_val

    raise ValueError(f"Unsupported UOM: {qty_uom!r}")
