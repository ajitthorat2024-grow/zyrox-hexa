"""Patterns for the redaction engine (ADR-0024).

Every pattern is written to run in linear time: no nested quantifiers and bounded gaps after a
cue word. EMAIL_OR_UPI has a look-behind so a long local part is tried from its start only;
NUMBER_RUN is linear because a run of 9 or more digits is consumed whole by one match. Digits use
``\\d`` so Devanagari digits are found; letter codes (PAN, IFSC) use ASCII classes and ignore case.
"""

import re

MASK = "*"

# Local part, "@", then a handle. A handle with a dot is an email; without a dot it is a UPI id.
_LOCAL = "A-Za-z0-9._%+_-"
EMAIL_OR_UPI = re.compile(
    rf"(?<![{_LOCAL}])([{_LOCAL}])[{_LOCAL}]*@([A-Za-z0-9])[A-Za-z0-9-]*((?:\.[A-Za-z0-9-]+)*)"
)

PAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])", re.IGNORECASE)
IFSC = re.compile(r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])", re.IGNORECASE)

# Aadhaar: twelve digits, only after a cue word. The cue stays; only the number is replaced.
AADHAAR = re.compile(
    r"(?P<cue>aadhaar|aadhar|adhar|adhaar|आधार)(?P<gap>\D{0,30}?)"
    r"(?P<num>(?<!\d)\d{4}[ \t\u00a0\n.-]{0,4}\d{4}[ \t\u00a0\n.-]{0,4}\d{4}(?!\d))",
    re.IGNORECASE,
)

# Account number: nine or more digits right after A/c, account no, bank account number.
ACCOUNT = re.compile(
    r"(?P<cue>(?<![A-Za-z])(?:a/c|acct?|account)(?:\s*(?:no\.?|number|num\.?|#))?[\s:.-]*)"
    r"(?P<num>\d(?:[ -]?\d){8,})",
    re.IGNORECASE,
)

# A date (2026-12-14, 05-11-2026, 05.11.2026) is never part of a digit run, even if a time or a
# number follows it with a space.
_DATE = r"(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{1,2}\.\d{1,2}\.\d{4})(?!\d)"
# Between digit groups: one space or hyphen always; several spaces or a dot only when both
# neighbouring groups are short (5 digits or fewer), so "482913  771204" and "1234567890.50"
# are not joined but "98765  43210" and "98765.43210" are.
# Space, NBSP and tab all count as a space; a spaced hyphen ("98765 - 43210") is one separator.
# Newlines are not separators (two lines are two numbers).
_SP = r"[ \t\u00a0]"
_SEP = rf"(?:{_SP}-{_SP}|[ \t\u00a0-]|(?<!\d{{6}})(?:{_SP}+|\.)(?!\d{{6}}))"
_STEP = rf"(?![ \t\u00a0.-]*{_DATE}){_SEP}?\d"
NUMBER_RUN = re.compile(
    rf"(?P<date>(?<!\d){_DATE})"
    rf"|(?P<num>\(\d{{3,5}}\) ?\d(?:{_STEP}){{5,}}|\+?\d(?:{_STEP}){{8,}})"
)

CARD_MIN_DIGITS = 13
CARD_MAX_DIGITS = 19
