#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

INGEST=false
for arg in "$@"; do
    case "$arg" in
        --ingest)
            INGEST=true
            ;;
        -h|--help)
            echo "Usage: ./run.sh [--ingest]"
            echo "  --ingest  Start BazaarPulse & Partner Freight API briefly to ingest external feeds before launching the Control Tower."
            exit 0
            ;;
        *)
            echo "Unknown argument: $arg" >&2
            echo "Usage: ./run.sh [--ingest]" >&2
            exit 1
            ;;
    esac
done

# 1. Resolve Python environment (.venv preferred, else system python3 with deps, else create .venv)
if [ -x ".venv/bin/python" ]; then
    PYTHON=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1 && python3 -c "import fastapi, uvicorn, httpx, bs4" >/dev/null 2>&1; then
    PYTHON="$(command -v python3)"
else
    echo "Creating virtual environment in .venv and installing requirements.txt..."
    python3 -m venv .venv
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r requirements.txt
    PYTHON=".venv/bin/python"
fi

# 2. Build data/analytics.db if missing
if [ ! -f "data/analytics.db" ]; then
    SOURCE_DB="${KESTREL_SOURCE_DB_PATH:-}"
    if [ -n "$SOURCE_DB" ] && [ -f "$SOURCE_DB" ]; then
        echo "Building data/analytics.db from KESTREL_SOURCE_DB_PATH ($SOURCE_DB)..."
    elif [ -f "data/kestrel_ops.db" ]; then
        echo "Building data/analytics.db from data/kestrel_ops.db..."
    elif [ -f "data/sample/kestrel_ops_sample.db" ]; then
        echo "data/kestrel_ops.db not found; building data/analytics.db from data/sample/kestrel_ops_sample.db..."
    else
        echo "Error: No source DB found (checked KESTREL_SOURCE_DB_PATH, data/kestrel_ops.db, data/sample/kestrel_ops_sample.db)." >&2
        exit 1
    fi
    "$PYTHON" -m src.etl.analytics_builder
fi

# 3. Optional external feed ingestion
if [ "$INGEST" = true ]; then
    BP_PID=""
    PA_PID=""
    cleanup_ingest() {
        if [ -n "$BP_PID" ] && kill -0 "$BP_PID" 2>/dev/null; then
            kill "$BP_PID" 2>/dev/null || true
            wait "$BP_PID" 2>/dev/null || true
        fi
        if [ -n "$PA_PID" ] && kill -0 "$PA_PID" 2>/dev/null; then
            kill "$PA_PID" 2>/dev/null || true
            wait "$PA_PID" 2>/dev/null || true
        fi
    }
    trap cleanup_ingest EXIT INT TERM

    echo "Starting temporary BazaarPulse (:8080) and Partner Freight API (:8088)..."
    "$PYTHON" -m http.server 8080 --directory bazaarpulse_site >/dev/null 2>&1 &
    BP_PID=$!
    "$PYTHON" partner_api/server.py >/dev/null 2>&1 &
    PA_PID=$!

    "$PYTHON" - <<'PY'
import time
import httpx

targets = [
    ("BazaarPulse", "http://localhost:8080/"),
    ("Partner API", "http://localhost:8088/v1/health"),
]
deadline = time.monotonic() + 15.0
for name, url in targets:
    headers = {"X-API-Key": "kp_live_7f3a9c21"} if "8088" in url else {}
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, headers=headers, timeout=1.0)
            if r.status_code < 500:
                break
        except Exception:
            pass
        time.sleep(0.25)
    else:
        raise SystemExit(f"Timed out waiting for {name} at {url}")
PY

    echo "Ingesting BazaarPulse competitor prices..."
    "$PYTHON" -m src.etl.bazaarpulse_ingestor

    echo "Ingesting Partner Freight API invoices..."
    "$PYTHON" -m src.etl.freight_ingestor

    cleanup_ingest
    trap - EXIT INT TERM
fi

# 4. Launch Control Tower
echo "Starting Kestrel Provisions Control Tower at http://localhost:8000 ..."
exec "$PYTHON" -m uvicorn src.api.app:app --host 0.0.0.0 --port 8000
