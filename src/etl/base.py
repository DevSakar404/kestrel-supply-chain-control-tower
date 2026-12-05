"""Abstract base classes for ETL builders and external data ingestors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseBuilder(ABC):
    """Template-method base class for analytical database builders."""

    @abstractmethod
    def extract(self) -> None:
        """Read raw data from source systems without mutating sources."""

    @abstractmethod
    def transform(self) -> None:
        """Clean, normalize, and enrich extracted records into target models."""

    @abstractmethod
    def load(self) -> None:
        """Persist transformed dimensions, facts, indexes, and audits."""

    @abstractmethod
    def verify(self) -> dict[str, Any]:
        """Run post-load sanity checks and return a verification summary."""

    def run(self) -> dict[str, Any]:
        """Execute the full Extract -> Transform -> Load -> Verify lifecycle."""
        self.extract()
        self.transform()
        self.load()
        return self.verify()


class BaseIngestor(ABC):
    """Abstract base class for external source ingestors (e.g., web scrapers)."""

    @abstractmethod
    def fetch(self) -> Any:
        """Fetch raw payload from the external source."""

    @abstractmethod
    def normalize(self, raw_payload: Any) -> list[dict[str, Any]]:
        """Normalize raw payload into structured records."""

    @abstractmethod
    def persist(self, records: list[dict[str, Any]]) -> int:
        """Persist normalized records and return the number of rows written."""

    @abstractmethod
    def is_cached(self) -> bool:
        """Return True if valid cached data already exists."""

    def run(self, force: bool = False) -> dict[str, Any]:
        """Execute Fetch -> Normalize -> Persist unless already cached."""
        if not force and self.is_cached():
            return {"status": "cached", "persisted": 0}
        raw = self.fetch()
        records = self.normalize(raw)
        count = self.persist(records)
        return {"status": "ingested", "persisted": count}
