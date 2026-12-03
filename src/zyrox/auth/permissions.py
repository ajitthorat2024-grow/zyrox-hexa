"""What each role may do. The dashboard only hides buttons; the API checks these itself."""

PERMISSIONS: dict[str, list[str]] = {
    "admin": [
        "approvals:decide",
        "messages:escalate",
        "messages:correct",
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
    ],
    "supervisor": [
        "approvals:assign",
        "audit:read",
        "audit:export",
        "knowledge:upload",
        "team:read",
    ],
    "agent": [
        "approvals:decide",
        "messages:escalate",
        "messages:correct",
        "spam:release",
        "chats:handle",
    ],
    "reviewer": ["messages:correct"],
    "ml_lead": [],
}


def permissions_for(role: str) -> list[str]:
    return list(PERMISSIONS.get(role, []))
