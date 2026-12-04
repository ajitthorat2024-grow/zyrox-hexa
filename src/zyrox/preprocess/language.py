"""Which language a message is written in (lingua, ADR-0006).

Limited to the languages our clients' customers write in, which also makes it fast and keeps
Hindi and Marathi (both Devanagari) apart. Hindi typed in Latin letters is read as English.
"""

from functools import lru_cache

from lingua import Language, LanguageDetector, LanguageDetectorBuilder

SUPPORTED = (
    Language.ENGLISH,
    Language.HINDI,
    Language.MARATHI,
    Language.BENGALI,
    Language.GUJARATI,
    Language.PUNJABI,
    Language.TAMIL,
    Language.TELUGU,
    Language.URDU,
)
MIN_LETTERS = 12  # too little text to tell: say "unknown" rather than guess
SAMPLE_CHARS = 2000


@lru_cache
def _detector() -> LanguageDetector:
    return LanguageDetectorBuilder.from_languages(*SUPPORTED).build()


def detect_language(text: str) -> str | None:
    """A two-letter code ("en", "hi", "mr" ...), or None when the text is too short or unclear."""
    sample = text[:SAMPLE_CHARS]
    if sum(1 for c in sample if c.isalpha()) < MIN_LETTERS:
        return None
    found = _detector().detect_language_of(sample)
    return None if found is None else found.iso_code_639_1.name.lower()
