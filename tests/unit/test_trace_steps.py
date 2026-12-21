"""PR 7: trace step mapping table and the `traces:read` permission (no database).

Spec: plan-pr7-traces.md (Interfaces, Mapping, Permissions unit).
"""

import pytest

from zyrox.audit_log import trace
from zyrox.auth.permissions import PERMISSIONS, permissions_for

STATUSES = {"info", "ok", "ai", "blocked", "sent"}


def test_traces_read_belongs_to_exactly_admin_supervisor_and_agent() -> None:
    holders = {role for role in PERMISSIONS if "traces:read" in permissions_for(role)}
    assert holders == {"admin", "supervisor", "agent"}
    assert permissions_for("nobody") == []


def test_the_step_mapping_table_has_fixed_names_and_valid_statuses() -> None:
    table = trace._STEPS
    assert table, "the mapping table must not be empty"
    for action, (name, status) in table.items():
        assert name and name == name.strip(), action
        assert "_" not in name and "." not in name, action  # never a raw action code
        assert status in STATUSES, action


@pytest.mark.parametrize(
    "action,name,status",
    [
        ("message.classified", "Classified", "ai"),
        ("compose.decided", "Reply decided", "ai"),
        ("send.blocked", "Send blocked", "blocked"),
        ("review.approved", "Approved by a person", "ok"),
        ("message.escalated", "Sent to a person", "info"),
    ],
)
def test_known_actions_are_in_the_table(action: str, name: str, status: str) -> None:
    assert trace._STEPS[action] == (name, status)


def test_the_data_classes_are_frozen_and_carry_the_agreed_fields() -> None:
    step = trace.StepData(name="Classified", detail="", offset_ms=0, status="ai", gate=None)
    data = trace.TraceData(
        trace_id="t",
        customer="",
        topic="",
        started_at=None,  # type: ignore[arg-type]  # shape check only, no database or clock needed
        total_ms=0,
        steps=[step],
        model_version="",
        policy_version="",
        manifest_id="",
    )
    assert data.steps[0].offset_ms == 0
    with pytest.raises(AttributeError):
        data.total_ms = 5  # type: ignore[misc]  # frozen dataclass must refuse this
