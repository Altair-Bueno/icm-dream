import re
from typing import List, Optional

_EXTENSIONS = (
    "c|h|cc|cpp|hpp|rs|py|go|ts|js|toml|json|ya?ml|md|sh|bb|bbappend"
    "|conf|cfg|txt|service|socket|timer|cmake|mk|patch|dts|dtsi|ini|xml"
    "|lock|tar\\.gz"
)

TOKEN_RE = re.compile(
    r"(?<![0-9A-Za-z])(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])[!#][0-9]{1,6}(?![0-9])"
    r"|(?<![A-Za-z0-9_.@-])(?:~|\.{1,2})?/[A-Za-z0-9_.@-]+(?:/[A-Za-z0-9_.@-]+)*"
    r"|(?<![A-Za-z0-9_.@/-])[A-Za-z0-9_.@-]+(?:/[A-Za-z0-9_.@-]+){2,}"
    r"|(?<![A-Za-z0-9_./-])(?:[A-Za-z0-9_.@-]+/)*\.?[A-Za-z0-9_-][A-Za-z0-9_.-]*\."
    r"(?:" + _EXTENSIONS + r")(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9-])--[a-z][a-z0-9-]{2,}"
    r"|(?<![0-9A-Za-z.])v?[0-9]+\.[0-9]+(?:\.[0-9]+)+(?![0-9])"
    r"|(?<![0-9])20[0-9]{2}-[01][0-9]-[0-3][0-9](?![0-9])"
    r"|(?<![0-9A-Z])01[0-9A-HJKMNP-TV-Z]{24}(?![0-9A-Z])"
)

_TRAILING = re.compile(r"[.,;:)]+$")

PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE)
ASSIGNMENT_RE = re.compile(
    r"(pass(?:word|phrase)?|psk|secret|token|api[_-]?key|private[_ -]?key)\s*[:=]\s*[^\s,;]{4,}",
    re.IGNORECASE,
)
VENDOR_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(?:ghp|glpat|xox[bp]|sk)-?[A-Za-z0-9_-]{16,}", re.IGNORECASE)
SECRET_RE = re.compile(
    "|".join(f"(?:{pattern.pattern})" for pattern in (ASSIGNMENT_RE, PRIVATE_KEY_RE, VENDOR_TOKEN_RE)),
    re.IGNORECASE,
)


def _assignment_kind(word: str) -> str:
    word = word.lower()
    if word.startswith("pass") or word == "psk":
        return "password"
    if word.startswith("api"):
        return "api-key"
    if word.startswith("private"):
        return "private-key"
    return word


def secret_kind(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    if PRIVATE_KEY_RE.search(text):
        return "private-key"
    match = ASSIGNMENT_RE.search(text)
    if match:
        return _assignment_kind(match.group(1))
    if VENDOR_TOKEN_RE.search(text):
        return "token"
    return None


def tokens(text: Optional[str]) -> List[str]:
    found = set()
    for match in TOKEN_RE.finditer(text or ""):
        token = _TRAILING.sub("", match.group(0))
        if len(token) > 2:
            found.add(token)
    return sorted(found)


def missing_tokens(toks: List[str], text: Optional[str]) -> List[str]:
    text = text or ""
    return [token for token in toks if token not in text]
