"""RED-AUDIT PR d: the AI Health count is in the API contract, the docs and the generated client.

No database. Interface assumed (the coder must match, or tell QA):
- `GET /api/v1/ai-ops` (operation id `get_ai_ops`, unchanged) returns two more fields:
  `pii_redacted_24h` (integer) and `pii_by_class_24h` (object, class name -> integer).
  Both are always present in the answer (0 and {} when nothing was hidden), so they are `required`
  in the generated TypeScript type (default value in the Python model).
- `pii_masking` (a constant `true`) is removed from `DataSettings`: the Settings tile no longer
  claims a fixed promise. `docs/03-api-contract.md` no longer says `pii_masking:true`.
- `docs/03-api-contract.md` documents both new fields in the `/ai-ops` row.
- `openapi.json` and `apps/dashboard/src/api/schema.ts` are regenerated (`make openapi`).
"""

import json
import re
from pathlib import Path
from typing import Any

from apps.api.main import app

ROOT = Path(__file__).resolve().parents[2]


def resolve(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = schema["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def ai_ops(schema: dict[str, Any]) -> dict[str, Any]:
    return resolve(schema, {"$ref": "#/components/schemas/AiOps"})


def test_the_ai_ops_operation_keeps_its_id_and_has_the_two_new_fields() -> None:
    schema = app.openapi()
    assert schema["paths"]["/api/v1/ai-ops"]["get"]["operationId"] == "get_ai_ops"
    props = ai_ops(schema)["properties"]
    assert props["pii_redacted_24h"]["type"] == "integer"
    by_class = props["pii_by_class_24h"]
    assert by_class["type"] == "object"
    assert by_class["additionalProperties"]["type"] == "integer"


def test_both_fields_are_always_in_the_answer() -> None:
    node = ai_ops(app.openapi())
    # With a default in the model they are not "required" in the request sense, but the generated
    # TypeScript type must not make them optional: the schema marks them as having a default.
    props = node["properties"]
    for name in ("pii_redacted_24h", "pii_by_class_24h"):
        assert name in node.get("required", []) or "default" in props[name]


def test_the_old_ai_ops_fields_are_unchanged() -> None:
    props = ai_ops(app.openapi())["properties"]
    for name in (
        "classified_24h",
        "auto_share",
        "latency_p95_ms",
        "error_rate",
        "eval_accuracy",
        "eval_labelled",
        "recent_calls",
    ):
        assert name in props


def test_the_settings_data_no_longer_claims_a_constant_pii_masking_flag() -> None:
    props = resolve(app.openapi(), {"$ref": "#/components/schemas/DataSettings"})["properties"]
    assert "pii_masking" not in props
    for name in ("retention_days", "max_auto_replies_per_hour", "region", "kms_key_alias"):
        assert name in props


def test_the_committed_openapi_json_matches_the_app() -> None:
    committed = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    props = ai_ops(committed)["properties"]
    assert "pii_redacted_24h" in props and "pii_by_class_24h" in props
    settings = resolve(committed, {"$ref": "#/components/schemas/DataSettings"})["properties"]
    assert "pii_masking" not in settings


def test_the_generated_typescript_client_has_the_fields() -> None:
    ts = (ROOT / "apps/dashboard/src/api/schema.ts").read_text(encoding="utf-8")
    block = re.search(r"AiOps: \{(.*?)\n        \};", ts, re.S)
    assert block, "AiOps type not found"
    body = block.group(1)
    assert re.search(r"pii_redacted_24h\??: number;", body)
    assert re.search(r"pii_by_class_24h\??: \{\s*\[key: string\]: number;?\s*\}", body)
    assert not re.search(r"pii_masking", ts)
    # required in the type, not optional
    assert "pii_redacted_24h:" in body and "pii_by_class_24h:" in body


def test_the_api_contract_document_describes_the_new_fields_and_drops_the_old_promise() -> None:
    doc = (ROOT / "docs/03-api-contract.md").read_text(encoding="utf-8")
    row = next(line for line in doc.splitlines() if line.startswith("| GET | `/ai-ops`"))
    assert "pii_redacted_24h" in row and "pii_by_class_24h" in row
    assert "pii_masking" not in doc
