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

# ---------------------------------------------------------------------------------------------
# Names, addresses and PIN codes (RED-AUDIT PR b). Heuristics only: a cue word must be present.
# Every quantifier is bounded or possessive, so no pattern backtracks over long runs.
# ---------------------------------------------------------------------------------------------

NAME_MASK = "[NAME]"
ADDRESS_MASK = "[ADDRESS]"
MASKED_TOKENS = r"\[(?:NAME|ADDRESS|AADHAAR|PAN|UPI|IFSC)\]"

# A name word is a capital plus lowercase letters, or (after an unambiguous cue) lowercase letters
# only. A hyphen or an apostrophe may join parts (Mary-Ann, D'Souza). Initials and mask remnants
# ("A***") are not name words. A name is 1 to 4 words.
_JOIN = r"(?:['\u2019-][A-Za-z][a-z]*+){0,2}+"
_CAPW = rf"[A-Z](?:[a-z]++|(?=['\u2019-][A-Za-z])){_JOIN}"
_LOWW = rf"[a-z]{{2,}}+{_JOIN}"
_END = r"(?![A-Za-z0-9_*])"
_CAP_NAMES = rf"(?P<names>{_CAPW}{_END}(?:[ \t]++{_CAPW}{_END}){{0,3}})"
_ANY_NAMES = rf"(?P<names>(?:{_CAPW}|{_LOWW}){_END}(?:[ \t]++(?:{_CAPW}|{_LOWW}){_END}){{0,3}})"

# ``hon`` (honorific) takes capitalised names only; ``sign`` (sign-off) takes a lower-case name only
# when it sits on a later line. Greetings, "my name is" and "name:" take either.
CUE_NAME = re.compile(
    r"(?<![A-Za-z])(?P<cue>"
    r"(?i:dear|hi|hello|hey|namaste|namaskar)[ \t]++"
    r"|(?P<hon>(?:Mr|Mrs|Ms|Miss|Shri|Smt|Sri|Dr|Prof)\.?[ \t]++)"
    r"|(?i:my[ \t]++name[ \t]++is|mera[ \t]++naam)[ \t]++"
    r"|(?i:(?:customer[ \t]++)?(?:name|naam))[ \t]*+:[ \t]*+"
    r"|(?P<sign>(?i:thanks[ \t]++and[ \t]++regards|(?:best|warm|kind)[ \t]++regards"
    r"|regards|thanks|dhanyavad)[ \t]*+,[ \t]*+(?:\r?\n[ \t]*+){0,4}+)"
    rf"){_ANY_NAMES}"
)

# "<Name> ji": the name words just before "ji" (the cue is a lookahead, so "ji" stays outside).
JI_NAME = re.compile(rf"(?<![A-Za-z]){_CAP_NAMES}(?=[ \t]++(?i:ji)(?![A-Za-z]))")

# Devanagari has no capitals: up to 3 words after the cue, cut at a stop word or punctuation.
_DEV_WORD = r"[\u0900-\u0963\u0971-\u097f]++"
DEV_CUE_NAME = re.compile(
    r"(?<![\u0900-\u097f])(?P<cue>(?:मेरा[ \t]++नाम|श्रीमती|श्री|नमस्ते)[ \t]++)"
    rf"(?P<names>{_DEV_WORD}(?:[ \t]++{_DEV_WORD}){{0,2}})"
)

# A lower-case name has at most this many words.
LOWER_NAME_WORDS = 3

# Words that follow a cue but are not a person (lower case).
NAME_STOP = frozenset(
    {
        "customer",
        "valued",
        "sir",
        "madam",
        "team",
        "support",
        "desk",
        "care",
        "service",
        "sales",
        "admin",
        "helpdesk",
        "billing",
        "accounts",
        "everyone",
        "all",
        "there",
        "friend",
        "user",
        "regards",
        "thanks",
        "thank",
        "best",
        "warm",
        "kind",
        "dear",
        "hi",
        "hello",
        "hey",
        "namaste",
        "namaskar",
        "name",
        "naam",
        "mr",
        "mrs",
        "ms",
        "miss",
        "dr",
        "prof",
        "shri",
        "smt",
        "sri",
        # polite and business words that follow a greeting or sign-off
        "please",
        "pls",
        "plz",
        "kindly",
        "again",
        "guys",
        "folks",
        "everybody",
        "anyone",
        "someone",
        "unknown",
        "none",
        "nil",
        "na",
        "order",
        "orders",
        "refund",
        "refunds",
        "invoice",
        "invoices",
        "payment",
        "payments",
        "delivery",
        "complaint",
        "request",
        "ticket",
        "tickets",
        "world",
        "web",
        "wide",
        "your",
        "status",
        "update",
        "updates",
        "office",
        "offices",
        "department",
        "dept",
        "manager",
        "management",
        "shipping",
        "return",
        "returns",
        "account",
        "parcel",
        "package",
        "product",
        "booking",
        "subscription",
        "bill",
        "receipt",
        "quote",
        "enquiry",
        "inquiry",
        "query",
        "issue",
        "problem",
        "feedback",
        "details",
        "info",
        "information",
        "sirs",
        "mumbai",
        "delhi",
        "pune",
        "bangalore",
        "bengaluru",
        "chennai",
        "kolkata",
        "hyderabad",
        "ahmedabad",
        "jaipur",
        "surat",
        "lucknow",
        "noida",
        "gurgaon",
        "gurugram",
        "india",
        # small talk after a greeting
        "good",
        "morning",
        "afternoon",
        "evening",
        "night",
        "hope",
        "bro",
        "bhai",
        "urgent",
        "its",
        "whats",
        "just",
        "greetings",
        "wishes",
    }
)
# A capitalised stop word of this kind means the match is a team or role, not a person.
TEAM_STOP = frozenset(
    {
        "support",
        "team",
        "desk",
        "care",
        "service",
        "sales",
        "admin",
        "helpdesk",
        "billing",
        "accounts",
        "customer",
        "valued",
    }
)
# First words after a sign-off that start a sentence, so the line is not a name.
SIGN_STARTERS = frozenset(
    {"the", "this", "these", "that", "i", "we", "my", "our", "tomorrow", "today", "please", "thank"}
)
# Lower-case function words: they end a lower-case name ("my name is rahul sharma and ...").
# They are not checked against capitalised words, so a name like "Will" still works.
LOWER_STOP = frozenset(
    {
        "and",
        "or",
        "but",
        "is",
        "are",
        "was",
        "were",
        "am",
        "be",
        "been",
        "the",
        "a",
        "an",
        "i",
        "my",
        "me",
        "we",
        "our",
        "you",
        "he",
        "she",
        "it",
        "they",
        "this",
        "that",
        "these",
        "those",
        "to",
        "of",
        "for",
        "in",
        "on",
        "at",
        "by",
        "with",
        "from",
        "as",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "must",
        "shall",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "not",
        "no",
        "yes",
        "ok",
        "okay",
        "how",
        "what",
        "when",
        "where",
        "why",
        "who",
        "which",
        "if",
        "so",
        "then",
        "than",
        "here",
        "need",
        "want",
        "wanted",
        "just",
        "also",
        "still",
        "now",
        "today",
        "tomorrow",
        "yesterday",
        "about",
        "regarding",
        "re",
        "help",
        "check",
        "sent",
        "got",
        "get",
        "thank",
        "thanks",
        "wrote",
        "writing",
        "write",
        "say",
        "said",
        "ask",
        "asked",
        "any",
        "some",
        "all",
        "more",
        "new",
        "old",
        "very",
        "too",
    }
)
# Words that can sit before "<Name> ji" without being part of the name.
JI_STOP = NAME_STOP | frozenset(
    {
        "haan",
        "nahi",
        "yes",
        "ok",
        "okay",
        "theek",
        "accha",
        "bilkul",
        "aap",
        "aapka",
        "aapki",
        "aapke",
        "please",
    }
)
DEV_STOP = frozenset(
    {
        "है",
        "हैं",
        "ने",
        "को",
        "का",
        "की",
        "के",
        "से",
        "और",
        "जी",
        "में",
        "पर",
        "ग्राहक",
        "सर",
        "मैडम",
        "टीम",
        "श्री",
        "श्रीमती",
        "नमस्ते",
        "मेरा",
        "नाम",
    }
)

# Words that belong to an address (a second one makes a start cue an address).
_ADDR_WORDS = (
    r"road|rd|nagar|colony|sector|street|lane|marg|chowk|society|apartments?|apt|heights|towers?"
    r"|layout|block|floor|near|opp|opposite|village|district|city|extension|phase|enclave"
    r"|residency|complex|cross|avenue|gali|mohalla|park|bldg|building|wing|stage"
)
ADDRESS_LINE_HINT = re.compile(
    rf"(?<![A-Za-z])(?i:{_ADDR_WORDS})(?![A-Za-z])|(?<![\d])\d{{6}}(?!\d)"
)
PIN_IN_SPAN = re.compile(r"(?<!\d)\d{6}(?!\d)")

# Address: a label (needs a colon or a spaced dash) takes the rest of the span. The text may start
# on the next line ("Address:" then a line break).
ADDRESS_LABEL = re.compile(
    r"(?<![A-Za-z\u0900-\u097f])(?:(?i:address|pata)|पता)"
    r"(?:[ \t]*+:[ \t]*+(?:\r?\n[ \t]*+)?+|[ \t]++[-\u2013\u2014][ \t]++)(?=\S)"
)
# Not a postal address: "email address: ...", "IP address: ...", "please address: ..." (looked at
# just before the label).
NOT_POSTAL = re.compile(
    r"(?<![A-Za-z])(?i:e-?mail|ip|web|url|mac|please|will|can|could|would|should|must|shall|not|we"
    r"|i)[ \t]*\Z"
)
# Or a start cue followed by an id that holds a digit and is not a percentage, and then a second
# address token: a comma, an address word or a PIN within the next three words.
ADDRESS_START = re.compile(
    r"(?<![A-Za-z0-9])(?i:flat|house|door|plot|room|shop|building|bldg)\.?[ \t]*+"
    r"(?i:no\.?|number|#)?[ \t]*+(?=[A-Za-z0-9/-]*\d)[A-Za-z0-9/-]++(?!%)"
    rf"(?=[ \t]*+,|(?:[ \t]++[^\s,]++){{0,3}}?[ \t]++(?:(?i:{_ADDR_WORDS})(?![A-Za-z0-9])"
    r"|(?<!\d)\d{6}(?!\d)))"
)
# A span ends at a line break, the end of the text, or a full stop before a space.
SPAN_END = re.compile(r"[\r\n]|\.(?=[ \t\u00a0\r\n]|\Z)")
ABBREVIATION = re.compile(r"(?<![A-Za-z])(?:opp|nr|no|h|rd|st|bldg|apt|sec)\Z", re.IGNORECASE)
# Next-line rules: how many lines one address may cover, and how long a continuation line is.
ADDRESS_MAX_LINES = 6
ADDRESS_BLOCK_LINES = 3
ADDRESS_CONT_MAX = 60
BLANK_LINE = re.compile(r"[ \t]*(?:[\r\n]|\Z)")
ONE_LINE = re.compile(r"[^\r\n]*")

# PIN code: exactly six digits (ASCII or Devanagari) within 12 non-digit characters of a cue.
PIN = re.compile(
    r"(?<![A-Za-z])(?P<cue>(?i:pin[ \t]*code|pin)|पिन[ \t]*कोड|पिन)(?![A-Za-z\u0900-\u0963])"
    r"(?P<gap>[^\d\r\n]{0,12}?)(?<!\d)"
    r"(?P<num>[0-9\u0966-\u096f]{3}[ -]?[0-9\u0966-\u096f]{3})(?!\d)"
)

# Longest known name that is still a person's name; longer entries are ignored.
KNOWN_NAME_MAX = 120
# Shorter entries ("Al", "Bo") would hide ordinary words, so they are ignored.
KNOWN_NAME_MIN = 3
