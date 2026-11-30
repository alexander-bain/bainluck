"""Read a short, public sentence from a pull request's SHIP field."""

import re

from model import public_title

SHIP_LINE = re.compile(
    r"(?:^|[·|]\s*)(?:[-*+]\s+)?(?:\*\*)?SHIP(?:\s+\([^)]*\))?"
    r"(?:\*\*)?:\s*(?:\*\*)?(.*)$",
    re.I,
)
SHIP_HEADING = re.compile(r"^#{2,6}\s+SHIP(?:\s+\([^)]*\))?$", re.I)
REFERENCE = re.compile(r"(?:\bPR\s+#?|#)[0-9]+\b", re.I)


def plain_sentence(text: str, login: str | None = None) -> str | None:
    # The code in an aside often contains routes, test names or raw data values.
    text = re.sub(r"\([^()]*\x60[^()]*\)", "", text)
    text = re.sub(r"!?(\[([^]\n]+)\])\([^)]+\)", r"\2", text)
    text = re.sub(r"(?:https?://|www\.)[^\s<>()]+", "", text)
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text)
    text = REFERENCE.sub("", public_title(text))
    if login:
        text = re.sub(rf"(?<![\w-]){re.escape(login)}(?![\w-])", "", text, flags=re.I)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+([,:!?])", r"\1", text.replace("**", "").replace("\x60", ""))
    text = " ".join(text.split()).strip(" ,:—")
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text, maxsplit=1)[0]
    if not any(letter.isalpha() for letter in first):
        return None
    return first[0].upper() + first[1:] + ("" if first[-1] in ".!?" else ".")


def ship_summary(body: str, login: str | None = None) -> str | None:
    """Support inline SHIP labels and the first sentence under a SHIP heading."""
    fence = None
    waiting_for_text = False
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith(("\x60\x60\x60", "~~~")):
            marker = line[:3]
            if fence == marker:
                fence = None
            elif fence is None:
                fence = marker
        if fence or not line or line.startswith((">", "\x60\x60\x60", "~~~")):
            continue
        if match := SHIP_LINE.search(line):
            if match[1].strip():
                return plain_sentence(match[1], login)
            waiting_for_text = True
        elif SHIP_HEADING.fullmatch(line):
            waiting_for_text = True
        elif re.match(r"^#{1,6}\s", line):
            waiting_for_text = False
        elif waiting_for_text:
            return plain_sentence(re.sub(r"^[-*+]\s+", "", line), login)
    return None
