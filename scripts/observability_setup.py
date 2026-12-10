"""One-time local setup for Prometheus and Grafana (ADR-0017). Local only.

Adds `METRICS_TOKEN` and `GRAFANA_ADMIN_PASSWORD` to `.env` when they are missing, and writes the
token file Prometheus mounts (`infra/local/prometheus/metrics_token`, git-ignored). It never prints
the secrets. Restart the API and worker afterwards so they pick up the token.
"""

import secrets
import sys
from pathlib import Path

from zyrox.common.config import get_settings

ROOT = Path(__file__).resolve().parents[1]
TOKEN_FILE = ROOT / "infra" / "local" / "prometheus" / "metrics_token"


def main() -> int:
    if get_settings().environment != "local":
        print("Refusing: this is for a local machine only.", file=sys.stderr)
        return 1
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    added = []
    for key in ("METRICS_TOKEN", "GRAFANA_ADMIN_PASSWORD"):
        if not values.get(key):
            values[key] = secrets.token_urlsafe(24)
            lines = [line for line in lines if not line.startswith(f"{key}=")]
            lines.append(f"{key}={values[key]}")
            added.append(key)
    if added:
        env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    TOKEN_FILE.write_text(values["METRICS_TOKEN"], encoding="utf-8")
    print(f"Added to .env: {', '.join(added) or 'nothing (already there)'}")
    print(f"Wrote {TOKEN_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
