"""What each role may do. The dashboard only hides buttons; the API checks these itself."""

PERMISSIONS: dict[str, list[str]] = {
    "admin": [
        "approvals:decide",
        "messages:escalate",
        "messages:correct",
        "spam:read",
        "spam:release",
        "spam:block",
        "chats:handle",
        "audit:read",
        "audit:export",
        "knowledge:upload",
        "knowledge:approve",
        "connectors:manage",
        "settings:manage",
        "team:read",
        "team:manage",
        "ai:read",
        "traces:read",
    ],
    "supervisor": [
        "spam:read",
        "approvals:assign",
        "audit:read",
        "audit:export",
        "knowledge:upload",
        "team:read",
        "traces:read",
    ],
    "agent": [
        "approvals:decide",
        "messages:escalate",
        "messages:correct",
        "spam:read",
        "spam:release",
        "chats:handle",
        "traces:read",
    ],
    "reviewer": ["messages:correct", "spam:read"],
    "ml_lead": [],
}


def permissions_for(role: str) -> list[str]:
    return list(PERMISSIONS.get(role, []))
