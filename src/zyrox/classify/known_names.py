"""The one place that turns a sender display name into the `known_names` the redactor hides."""


def known_names_from(from_name: str | None) -> list[str]:
    """[] for a missing or blank name, else a new one-element list with the stripped name."""
    name = (from_name or "").strip()
    return [name] if name else []
