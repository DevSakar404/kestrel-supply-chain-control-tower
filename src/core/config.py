"""Centralized configuration for the Kestrel Provisions Control Tower."""

from dataclasses import dataclass, field
import os
from pathlib import Path

from src.core.domain import DEFAULT_CITY_MAP

_DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv_file(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ (without overwriting existing vars)."""
    path = env_path or (_DEFAULT_PROJECT_ROOT / ".env")
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value:
            os.environ.setdefault(key, value)


def _resolve_source_db_path() -> Path:
    """Resolve source DB path: KESTREL_SOURCE_DB_PATH > kestrel_ops.db > sample DB."""
    load_dotenv_file()
    override = os.environ.get("KESTREL_SOURCE_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    primary = _DEFAULT_PROJECT_ROOT / "data" / "kestrel_ops.db"
    if primary.is_file():
        return primary
    sample = _DEFAULT_PROJECT_ROOT / "data" / "sample" / "kestrel_ops_sample.db"
    if sample.is_file():
        return sample
    return primary


@dataclass(frozen=True)
class Settings:
    """Immutable application settings with project paths and domain thresholds."""

    project_root: Path = _DEFAULT_PROJECT_ROOT
    source_db_path: Path = field(default_factory=_resolve_source_db_path)
    analytics_db_path: Path = _DEFAULT_PROJECT_ROOT / "data" / "analytics.db"
    qa_trace_log_path: Path = _DEFAULT_PROJECT_ROOT / "data" / "qa_traces.jsonl"
    fy_start_month: int = 4
    otif_max_delay_minutes: int = 0
    late_threshold_minutes: int = 120
    partner_api_url: str = "http://localhost:8088"
    partner_api_key: str = "kp_live_7f3a9c21"
    bazaarpulse_url: str = "http://localhost:8080"
    http_timeout_s: float = 15.0
    max_retries: int = 6
    city_normalization_map: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_CITY_MAP)
    )
