"""Small, deterministic text post-processing helpers."""


def apply_replacements(text: str, replacements: dict[str, str] | None) -> str:
    """Apply literal replacements, longest source first, without regex surprises."""
    result = text.strip()
    if not replacements:
        return result
    for source in sorted(replacements, key=len, reverse=True):
        if source:
            result = result.replace(source, replacements[source])
    return result.strip()
