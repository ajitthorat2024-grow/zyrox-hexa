"""Write the API's OpenAPI schema to openapi.json: `python -m scripts.export_openapi`."""

import json
from pathlib import Path

from apps.api.main import app

OUTPUT = Path(__file__).resolve().parents[1] / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
