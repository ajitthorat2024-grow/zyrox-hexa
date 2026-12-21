"""Names, addresses and PIN codes for the redaction engine (RED-AUDIT PR b, ADR-0024).

Heuristics only: no NER and no word lists of real names. A name is hidden when a cue word
introduces it (greeting, "my name is", honorific, name field, sign-off, "<Name> ji", Devanagari
cues) or when it is one of ``known_names`` (the sender display name, the matched customer).
Every function takes text and returns ``(new_text, count)``; counts are numbers only.
"""

import re
from collections.abc import Callable, Sequence
from functools import lru_cache

from zyrox.guardrails import pii_patterns as p

_WORD = re.compile(r"\S+")
_Pick = Callable[[re.Match[str]], tuple[int, int] | None]


def _words(m: re.Match[str]) -> list[re.Match[str]]:
    return list(_WORD.finditer(m["names"]))


def _pick_cue_name(m: re.Match[str]) -> tuple[int, int] | None:
    words = _words(m)
    first_lower = words[0][0][0].islower()
    if first_lower and (m["hon"] or (m["sign"] and "\n" not in m["sign"])):
        return None  # "Dr rahul", "thanks, appreciate it": not a name
    if m["sign"] and words[0][0].lower() in p.SIGN_STARTERS:
        return None  # "Thanks,\n\nThe order is late": a sentence, not a name
    kept: list[re.Match[str]] = []
    lower = 0
    seen_capital = False
    for w in words:
        word = w[0]
        if word.lower() in p.NAME_STOP:
            if not kept:
                return None  # "Hello Please check": no name at all
            if word[0].isupper() and word.lower() in p.TEAM_STOP:
                return None  # "Support Desk": a team, not a person
            break  # "Hello Asha Please ...": the name ends before the stop word
        if word[0].islower():
            if word in p.LOWER_STOP or seen_capital or lower >= p.LOWER_NAME_WORDS:
                break
            lower += 1
        else:
            seen_capital = True
        kept.append(w)
    if not kept:
        return None
    return m.start("names"), m.start("names") + kept[-1].end()


def _pick_ji_name(m: re.Match[str]) -> tuple[int, int] | None:
    words = _words(m)
    last_stop = max((i for i, w in enumerate(words) if w[0].lower() in p.JI_STOP), default=-1)
    if last_stop == len(words) - 1:
        return None
    return m.start("names") + words[last_stop + 1].start(), m.end("names")


def _pick_devanagari_name(m: re.Match[str]) -> tuple[int, int] | None:
    kept = []
    for w in _words(m):
        if w[0] in p.DEV_STOP:
            break
        kept.append(w)
    if not kept:
        return None
    return m.start("names"), m.start("names") + kept[-1].end()


def _mask_names(text: str, pattern: re.Pattern[str], pick: _Pick) -> tuple[str, int]:
    out: list[str] = []
    pos = count = 0
    cue = "cue" in pattern.groupindex
    while m := pattern.search(text, pos):
        span = pick(m)
        if span is None:
            # Not a person: carry on right after the cue so a later cue is still seen.
            stop = m.end("cue") if cue else m.end()
            out.append(text[pos:stop])
            pos = stop
            continue
        out.append(text[pos : span[0]])
        out.append(p.NAME_MASK)
        count += 1
        pos = span[1]
    out.append(text[pos:])
    return "".join(out), count


def mask_cue_names(text: str) -> tuple[str, int]:
    """Hide names that follow a cue word. The cue stays; only the name is replaced."""
    total = 0
    for pattern, pick in (
        (p.CUE_NAME, _pick_cue_name),
        (p.DEV_CUE_NAME, _pick_devanagari_name),
        (p.JI_NAME, _pick_ji_name),
    ):
        text, n = _mask_names(text, pattern, pick)
        total += n
    return text, total


@lru_cache(maxsize=64)
def _known_pattern(names: tuple[str, ...]) -> re.Pattern[str] | None:
    seen: dict[str, str] = {}
    for name in names:
        parts = name.split()
        joined = " ".join(parts)
        if len(joined) < p.KNOWN_NAME_MIN or len(joined) > p.KNOWN_NAME_MAX:
            continue
        seen.setdefault(joined.lower(), r"\s+".join(re.escape(x) for x in parts))
    if not seen:
        return None
    longest_first = sorted(seen, key=len, reverse=True)
    alternatives = "|".join(seen[k] for k in longest_first)
    edge = r"[\w*ऀ-ॿ]"
    # Masked tokens are matched first and skipped: a name like "Name" never eats "[NAME]", and
    # "test" never eats the domain of "a***@b***.test" (a word with a star in it is masked data).
    return re.compile(
        rf"(?P<tok>{p.MASKED_TOKENS}|(?<!\S)\S*?\*\S*)|(?<!{edge})(?:{alternatives})(?!{edge})",
        re.IGNORECASE,
    )


def mask_known_names(text: str, known_names: Sequence[str]) -> tuple[str, int]:
    """Hide the given names anywhere: whole word, any case, any whitespace between parts."""
    pattern = _known_pattern(tuple(known_names))
    if pattern is None:
        return text, 0
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        if m["tok"]:
            return m[0]
        count += 1
        return p.NAME_MASK

    return pattern.sub(repl, text), count


def _line_end(text: str, pos: int) -> tuple[int, bool]:
    """End of the address text that starts at ``pos``, and whether a line break ended it."""
    while m := p.SPAN_END.search(text, pos):
        if m[0] != "." or not p.ABBREVIATION.search(text[max(0, m.start() - 5) : m.start()]):
            return m.start(), m[0] != "."
        pos = m.end()
    return len(text), False


def _ends_with_comma(text: str, start: int, end: int) -> bool:
    while end > start and text[end - 1] in " \t":
        end -= 1
    return end > start and text[end - 1] == ","


def _next_line(text: str, end: int) -> int | None:
    """Start of the next line when it is not blank, else None."""
    pos = end + 2 if text.startswith("\r\n", end) else end + 1
    if _is_blank_from(text, pos):
        return None
    return pos


def _is_blank_from(text: str, pos: int) -> bool:
    """True when only spaces/tabs sit between ``pos`` and a line break or the end of the text."""
    size = len(text)
    while pos < size and text[pos] in " \t":
        pos += 1
    return pos >= size or text[pos] in "\r\n"


def _continues(text: str, start: int, end: int, nxt: int, block: bool) -> bool:
    """Does the next line belong to the same address?"""
    if _ends_with_comma(text, start, end):
        return True
    line = p.ONE_LINE.match(text, nxt)
    if line is None or line.end() - nxt > p.ADDRESS_CONT_MAX:
        return False
    if block:
        return True
    # A short line with an address word or a PIN, when the address has no PIN yet.
    return bool(p.ADDRESS_LINE_HINT.search(line[0])) and not p.PIN_IN_SPAN.search(text, start, end)


def _span_end(text: str, start: int, block: bool = False) -> int:
    """Where an address that begins at ``start`` stops (trailing spaces left out)."""
    pos = start
    limit = p.ADDRESS_BLOCK_LINES if block else p.ADDRESS_MAX_LINES
    for lines in range(1, limit + 1):
        end, broke = _line_end(text, pos)
        nxt = _next_line(text, end) if broke else None
        if nxt is None or lines == limit or not _continues(text, start, end, nxt, block):
            break
        pos = nxt
    while end > start and text[end - 1].isspace():
        end -= 1
    return end


def _mask_spans(text: str, pattern: re.Pattern[str], labelled: bool) -> tuple[str, int]:
    out: list[str] = []
    pos = count = 0
    while m := pattern.search(text, pos):
        begin = m.end() if labelled else m.start()
        block = labelled and "\n" in m[0]
        end = max(_span_end(text, m.end(), block), m.end())
        postal = not (labelled and p.NOT_POSTAL.search(text[max(0, m.start() - 16) : m.start()]))
        if text.startswith(p.ADDRESS_MASK, m.end()) or not postal:
            if postal:
                end = m.end() + len(p.ADDRESS_MASK)
            out.append(text[pos:end])  # already masked, or an email/IP "address"
        else:
            out.append(text[pos:begin])
            out.append(p.ADDRESS_MASK)
            count += 1
        pos = end
    out.append(text[pos:])
    return "".join(out), count


def mask_addresses(text: str) -> tuple[str, int]:
    """Hide postal addresses: after a label, or from a start cue (flat, house, plot ...)."""
    text, labelled = _mask_spans(text, p.ADDRESS_LABEL, labelled=True)
    text, started = _mask_spans(text, p.ADDRESS_START, labelled=False)
    return text, labelled + started


def mask_pins(text: str) -> tuple[str, int]:
    """Hide a six-digit PIN code that has a cue word just before it."""
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return m["cue"] + m["gap"] + p.ADDRESS_MASK

    return p.PIN.sub(repl, text), count
