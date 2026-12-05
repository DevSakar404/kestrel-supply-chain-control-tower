"""Data quality audit domain service exposing dq_summary anomalies."""

from __future__ import annotations

from src.services.base import BaseAnalyticsService, DQAnomalyRow


class DataQualityService(BaseAnalyticsService):
    """Provides transparency into ETL data-quality exclusions and anomaly counts."""

    def list_anomalies(self) -> list[DQAnomalyRow]:
        """Return all rows from dq_summary ordered deterministically."""
        rows = self._repo.fetch_all(
            """
            SELECT anomaly_key, description, record_count, notes
            FROM dq_summary
            ORDER BY rowid ASC
            """
        )
        return [
            DQAnomalyRow(
                anomaly_key=str(row["anomaly_key"]),
                description=str(row["description"]),
                record_count=int(row["record_count"]),
                notes=str(row["notes"]) if row["notes"] is not None else None,
            )
            for row in rows
        ]
