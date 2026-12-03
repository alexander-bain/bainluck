"""Choose public copy for the Factory's reader-facing releases."""

import re

from model import PACIFIC, instant, public_title
from signals import TRUSTED, is_test_file

FIELD = re.compile(
    r"(?:^|[·|]\s*)(?:[-*+]\s+)?(?:\*\*)?"
    r"(?P<kind>SHIP|What a reader (?:sees|gets))(?:\s+\([^)]*\))?(?:\*\*)?"
    r"(?:\s*(?::|[—–])\s*(?:\*\*)?(?P<text>.*)|\s*$)",
    re.I,
)
REFERENCE = re.compile(r"(?:\bPR\s+#?|#)[0-9]+\b", re.I)
CODE_NAME = re.compile(
    r"\b(?:[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|[A-Za-z]*[a-z][A-Z][A-Za-z0-9]*)\b"
)
JARGON = re.compile(
    r"\x60|(?:^|\s)/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+|\b(?:HTTP|JSON|SQL|GraphQL|CI|"
    r"PostgreSQL|Redis|SHA|TestFlight|pytest|API|endpoint|cache|dedup|fetch|retries|"
    r"server errors?|telemetry|cold read|startup warm)\b|"
    r"(?<![\w])[\w.-]+\.(?:py|tsx?|jsx?|swift|json|ya?ml|md|csv|html|css|sql|"
    r"xml|toml|sh|txt|lock|ini|env)\b",
    re.I,
)
INTERNAL_TITLE = re.compile(
    r"^(?:test|obs|observability|ci|chore|refactor|docs|build|ops)(?:\([^)]*\))?!?:",
    re.I,
)
INTERNAL_DIRS = (
    ".github/",
    "docs/",
    "scripts/",
    "tools/",
    "backend/scripts/",
    "frontend/app/admin/",
    "frontend/components/admin/",
    "backend/app/routes/admin",
)
SURFACE_DIRS = ("frontend/app/", "frontend/components/", "backend/app/routes/", "ios/")
LIVE_NUMBER = re.compile(
    r"^LIVE\s+\d+\b[^#\n]*#([1-9][0-9]*)\b(?:(?!\bTURN\b).)*\bis live\b", re.I
)
RESULT = re.compile(r"^Result:\s*not fixed\b", re.I)
LIVE_COPY_LIMIT = 140


def visible_lines(body: str):
    fence = None
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith(("\x60\x60\x60", "~~~")):
            marker = line[:3]
            if fence == marker:
                fence = None
            elif fence is None:
                fence = marker
            continue
        if line and not fence and not line.startswith(">"):
            yield line


def within_live_copy_limit(text: str) -> bool:
    # Match JavaScript String.length so the page accepts the copy we publish.
    return len(text.encode("utf-16-le", errors="surrogatepass")) <= 2 * LIVE_COPY_LIMIT


def _has_internal_copy(text: str) -> bool:
    code_words = re.sub(r"\b(?:iPhone|iPad|macOS|GitHub)\b", "", text)
    return bool(
        JARGON.search(text)
        or CODE_NAME.search(code_words)
        or re.search(r"https?://|www\.|…|\.{3}|\[Bug Report\]", text, re.I)
    )


def plain_sentence(text: str | None, login: str | None = None) -> str | None:
    """Read the builder's line whole, or leave it out if it can't be published."""
    if not isinstance(text, str):
        return None
    sentence = text.strip()
    if (
        not within_live_copy_limit(sentence)
        or len(sentence.splitlines()) != 1
        or _has_internal_copy(sentence)
        or REFERENCE.search(sentence)
        or re.search(r"#|\]\(|</?[A-Za-z]|\*\*|__", sentence)
        or public_title(sentence) != sentence
        or (login and re.search(rf"(?<![\w-]){re.escape(login)}(?![\w-])", sentence, re.I))
        or not any(letter.isalpha() for letter in sentence)
    ):
        return None
    return sentence


def _legacy_ship_sentence(text: str, login: str | None) -> str | None:
    text = re.sub(r"!?\[([^]\n]+)\]\([^)]+\)", r"\1", text)
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text, maxsplit=1)[0]
    if _has_internal_copy(first):
        return None
    first = public_title(re.sub(r"</?[A-Za-z][^>]*>", "", first))
    if "[email removed]" in first or "[account removed]" in first:
        return None
    if login:
        first = re.sub(rf"(?<![\w-]){re.escape(login)}(?![\w-])", "", first, flags=re.I)
    first = REFERENCE.sub("", first).replace("**", "").replace("__", "")
    first = re.sub(r"\(\s*\)", "", first)
    first = re.sub(r"\s+([.,:!?])", r"\1", first)
    first = " ".join(first.split()).strip(" ,:—")
    if not any(letter.isalpha() for letter in first):
        return None
    sentence = first[0].upper() + first[1:] + ("" if first[-1] in ".!?" else ".")
    return sentence if within_live_copy_limit(sentence) else None


def copy_fields(body: str, login: str | None = None):
    copy = {}
    waiting = None
    visible_body = re.sub(r"<!--.*?(?:-->|$)", "", body, flags=re.S)
    for line in visible_lines(visible_body):
        heading = re.match(r"^#{1,6}\s+", line)
        content = line[heading.end() :] if heading else line
        if match := FIELD.search(content):
            key = "ship" if match["kind"].lower() == "ship" else "reader"
            candidate = match["text"]
            waiting = None
            if not candidate or not candidate.strip():
                if key == "ship" or candidate is None:
                    waiting = key
                continue
        elif heading or not waiting:
            waiting = None
            continue
        else:
            key, waiting = waiting, None
            candidate = re.sub(r"^[-*+]\s+", "", line)

        parse = plain_sentence if key == "reader" else _legacy_ship_sentence
        if sentence := parse(candidate, login):
            copy.setdefault(key, sentence)
    return copy


def failed_release_posts(comments, issue_number):
    failures = {}
    for comment in sorted(
        comments, key=lambda row: (instant(row["created_at"]), row.get("id", 0))
    ):
        identifier = comment.get("id")
        if (
            comment.get("author_association") not in TRUSTED
            or type(identifier) is not int
            or identifier < 1
        ):
            continue
        body = (comment.get("body") or "").split("\n---\n_Generated by ", 1)[0]
        lines = [line.replace("**", "") for line in visible_lines(body)]
        if not lines or lines[-1] != "— Fable (coordinator)":
            continue
        heading = re.sub(r"\[(#[0-9]+)\]\([^)]+\)", r"\1", lines[0])
        match = LIVE_NUMBER.match(heading)
        # The signed LIVE 60 headline recorded the same result before the fixed-form line.
        if match and (
            any(RESULT.match(line) for line in lines[1:])
            or re.search(r"\bis live and did not fix\b", heading, re.I)
        ):
            failures[int(match[1])] = {
                "issue": issue_number,
                "comment": identifier,
                "at": comment["created_at"],
            }
    return failures


def reader_facing(pull):
    files = pull.get("files") or []
    if not pull.get("files_complete") or not files:
        return False
    if INTERNAL_TITLE.match(pull["title"]) or all(
        is_test_file(file) or file.startswith(INTERNAL_DIRS) for file in files
    ):
        return False
    surfaces = [
        file
        for file in files
        if file.startswith(SURFACE_DIRS) and not is_test_file(file)
    ]
    if surfaces and all(file.startswith(INTERNAL_DIRS) for file in surfaces):
        return False
    # Startup warming/index work may touch the request route before changing what a reader gets.
    copy = pull.get("reader_copy") or {}
    return bool(copy.get("ship") or copy.get("reader")) or not re.search(
        r"\bstartup warm", pull["title"], re.I
    )


def area_text(files):
    files = [file for file in files if not is_test_file(file)]
    for words, area in (
        (("team_futures", "team-futures"), "team lists"),
        (("golf",), "golf charts"),
        (("factory",), "the Factory"),
        (("browse_", "CategoryBrowser"), "category browsing"),
        (("TeamSeasonJourney", "futures_history"), "season charts"),
        (("search",), "search"),
        (("game_markets",), "game pages"),
    ):
        if any(word.lower() in file.lower() for file in files for word in words):
            return f"A change to {area}."
    if any(file.startswith("ios/") for file in files):
        return "A change to the app."
    return "A change to Bain Luck."


def add_live_today(floor, snapshot):
    captured = instant(floor["generated_at"])
    today = captured.astimezone(PACIFIC).date()
    pulls = {pull["number"]: pull for pull in snapshot.get("pulls", [])}
    failures = snapshot.get("live_result_failures", {})
    for change in floor["changes"]:
        if (
            change["station"] != "Live"
            or instant(change["live_at"]).astimezone(PACIFIC).date() != today
        ):
            continue
        number = change["number"]
        pull = pulls.get(number)
        if not pull or not reader_facing(pull):
            continue
        result = failures.get(number)
        if result and instant(change["merged_at"]) <= instant(result["at"]) <= captured:
            change["live_today"] = {
                "text": "Live, but it did not fix the problem",
                "result": {"issue": result["issue"], "comment": result["comment"]},
            }
            continue
        copy = (pull.get("reader_copy") or {}) if pull.get("title_trusted") else {}
        text = plain_sentence(copy.get("reader")) or area_text(pull["files"])
        change["live_today"] = {"text": text}
