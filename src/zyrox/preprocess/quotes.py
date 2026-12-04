"""Split a message into what the customer just wrote, the older mail they quote, and a signature.

Cautious on purpose (ADR-0006): losing the customer's words is worse than keeping some old thread,
so every rule cuts only when it is sure, and forwards are never cut.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Split:
    reply: str  # what the AI reads
    quoted: str  # older mail the customer replied to
    signature: str
    is_forward: bool
    stripped: bool  # True if anything was cut off `reply`


_WROTE = re.compile(
    r"^\s*(on|am|le|el|el día)\b.{3,250}?(wrote|schrieb|a écrit|escribió)\s*:\s*$", re.I | re.S
)
_INDIC_WROTE = re.compile(r"(ने लिखा|ने लिखा था|यांनी लिहिले|ने लिहिले|ने कहा)\s*:\s*$")
_ORIGINAL = re.compile(r"^\s*-{3,}\s*original (message|appointment)\s*-{3,}\s*$", re.I)
_RULE = re.compile(r"^\s*[_\-=]{10,}\s*$")
_FORWARD_MARKER = re.compile(
    r"^\s*(-{3,}\s*forwarded message\s*-{3,}|begin forwarded message\s*:)\s*$", re.I
)
_FORWARD_SUBJECT = re.compile(r"^\s*(fwd?|fw|forward)\s*:", re.I)
_HEADER_KEYS = ("from", "sent", "date", "to", "cc", "subject")
_HEADER_LINE = re.compile(r"^\s*(from|sent|date|to|cc|subject)\s*:\s*\S", re.I)
_SIGNATURE_DELIMITER = re.compile(r"^--\s?$")
_MOBILE_FOOTER = re.compile(
    r"^\s*(sent from my (iphone|ipad|android|samsung|mobile|blackberry|galaxy|phone)\b"
    r"|get outlook for (ios|android)\b"
    r"|sent from (mail|outlook) for (windows|ios|android)\b"
    r"|sent from yahoo mail\b"
    r"|sent (via|from) (my )?(proton ?mail|gmail|samsung)\b)",
    re.I,
)
_SIGNATURE_MAX_LINES = 12


def _unquote(line: str) -> str:
    """The line without any leading `>` markers, for matching."""
    return re.sub(r"^[>\s]+", "", line)


def _is_quoted(line: str) -> bool:
    return line.lstrip().startswith(">")


def _wrote_lines(lines: list[str], i: int) -> int:
    """How many lines an "On ... wrote:" attribution takes at line i (0 if there is none)."""
    line = _unquote(lines[i])
    if _WROTE.match(line) or _INDIC_WROTE.search(line):
        return 1
    # Plain-text mail wraps long lines: "On Mon, ... <a@b.example>" then "wrote:".
    if re.match(r"^\s*(on|am|le|el)\b", line, re.I) and i + 1 < len(lines):
        return 2 if _WROTE.match(line + " " + _unquote(lines[i + 1])) else 0
    return 0


def _header_block_at(lines: list[str], i: int) -> bool:
    """An Outlook-style `From: / Sent: / To: / Subject:` block starting at line i."""
    if not re.match(r"^\s*from\s*:\s*\S", lines[i], re.I):
        return False
    keys = {m.group(1).lower() for line in lines[i : i + 7] if (m := _HEADER_LINE.match(line))}
    return len(keys) >= 3 and "from" in keys and bool(keys & {"sent", "date"})


def _only_quoted_after(lines: list[str], start: int) -> bool:
    rest = [line for line in lines[start:] if line.strip()]
    return all(_is_quoted(line) for line in rest)


def _find_quote_start(lines: list[str]) -> int | None:
    for i in range(len(lines)):
        if _ORIGINAL.match(lines[i]):
            return i
        if _header_block_at(lines, i):
            # Include a separator line right above it (a row of underscores or dashes).
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            return j if j >= 0 and _RULE.match(lines[j]) else i
        taken = _wrote_lines(lines, i)
        # Cut at "wrote:" only if everything after it is quoted: otherwise the customer
        # answered between the quotes (an inline reply) and every word must stay.
        if taken and _only_quoted_after(lines, i + taken):
            return i
    # No attribution line: cut a block of `>` lines that runs to the very end.
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    start = end
    while start > 0 and (_is_quoted(lines[start - 1]) or not lines[start - 1].strip()):
        start -= 1
    while start < end and not _is_quoted(lines[start]):
        start += 1
    return start if start < end else None


def _split_signature(lines: list[str]) -> tuple[list[str], list[str]]:
    """Cut a signature off the end: the `-- ` delimiter or a mobile footer, near the end only."""
    count = len(lines)
    for i in range(count - 1, max(count - 1 - _SIGNATURE_MAX_LINES, -1), -1):
        if _SIGNATURE_DELIMITER.match(lines[i]) or _MOBILE_FOOTER.match(lines[i]):
            return lines[:i], lines[i:]
    return lines, []


def _join(lines: list[str]) -> str:
    return "\n".join(lines).strip()


def strip_quoted(text: str, subject: str = "") -> Split:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    is_forward = bool(_FORWARD_SUBJECT.match(subject)) or any(
        _FORWARD_MARKER.match(line) for line in lines
    )
    quoted_lines: list[str] = []
    body = lines
    if not is_forward:
        cut = _find_quote_start(lines)
        if cut is not None:
            body, quoted_lines = lines[:cut], lines[cut:]
    body, signature = _split_signature(body)
    reply = _join(body)
    stripped = bool(quoted_lines or signature)
    if not reply and text.strip():
        # Cutting would leave nothing (for example a reply that is only a quote): keep it all.
        return Split(_join(lines), "", "", is_forward, False)
    return Split(reply, _join(quoted_lines), _join(signature), is_forward, stripped)
