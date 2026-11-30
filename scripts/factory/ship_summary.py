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
LINKED_ISSUE = re.compile(
    r"\b(?:fix(?:es|ed)?|clos(?:es|ed)|resolves?|refs?|issue)\b[\s:*\x60]+\[?#([1-9][0-9]*)\b",
    re.I,
)
PREFIX = re.compile(
    r"^(?:(?:fix|feat|perf|web|ios|ranking|search|factory)(?:\([^)]*\))?!?:\s*"
    r"|#\d+:\s*|Ruling\s+\d+:\s*[A-Z]\s*[—–-]\s*)",
    re.I,
)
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
ISSUE_SYMPTOM = re.compile(
    r"^Slow read:|\btakes? (?:over|more than) (?:\d+|a|an|one) (?:seconds?|minutes?)\b",
    re.I,
)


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


def plain_sentence(text: str, login: str | None = None) -> str | None:
    text = re.sub(r"!?\[([^]\n]+)\]\([^)]+\)", r"\1", text)
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text, maxsplit=1)[0]
    code_words = re.sub(r"\b(?:iPhone|iPad|macOS|GitHub)\b", "", first)
    if (
        JARGON.search(first)
        or CODE_NAME.search(code_words)
        or re.search(r"https?://|www\.|…|\.{3}|\[Bug Report\]", first, re.I)
    ):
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
    return sentence if len(sentence) <= 140 else None


def copy_fields(body: str, title: str, login: str | None = None):
    copy = {}
    linked = []
    waiting = None
    for line in visible_lines(body):
        linked.extend(int(ref) for ref in LINKED_ISSUE.findall(line))
        heading = re.match(r"^#{1,6}\s+", line)
        content = line[heading.end() :] if heading else line
        if match := FIELD.search(content):
            key = "ship" if match["kind"].lower() == "ship" else "reader"
            candidate = match["text"]
            waiting = None
            if candidate and candidate.strip():
                if sentence := plain_sentence(candidate, login):
                    copy.setdefault(key, sentence)
            else:
                waiting = key
        elif heading:
            waiting = None
        elif waiting:
            if sentence := plain_sentence(re.sub(r"^[-*+]\s+", "", line), login):
                copy.setdefault(waiting, sentence)
            waiting = None
    linked.extend(int(ref) for ref in re.findall(r"#([1-9][0-9]*)\b", title))
    # Keep only verified copy or issue numbers. Raw descriptions never enter the cache.
    clean_title = REFERENCE.sub("", PREFIX.sub("", title))
    clean_title = re.sub(r"\(\s*\x60[^()\x60]+\x60\s*\)", "", clean_title)
    clean_title = CODE_NAME.sub("", clean_title)
    clean_title = re.sub(
        r"\s+under ruling \d+(?::\s*[A-Z])?\s*$", "", clean_title, flags=re.I
    )
    # Keep a title's meaning intact if its remaining numbers are part of the claim.
    if not re.search(r"\d", clean_title) and (
        sentence := plain_sentence(clean_title, login)
    ):
        copy["headline"] = sentence
    copy["issues"] = list(dict.fromkeys(linked))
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


def issue_copy(api, repo, numbers):
    if not numbers:
        return {}
    owner, name = repo.split("/")
    aliases = " ".join(
        f"i{number}:issueOrPullRequest(number:{number}){{... on Issue{{title}}}}"
        for number in sorted(numbers)
    )
    query = f'query {{repository(owner:"{owner}",name:"{name}"){{{aliases}}}}}'
    try:
        response = api.request("graphql", {"query": query})
    except (OSError, ValueError):
        return {}
    if not isinstance(response, dict):
        return {}
    issues = (response.get("data") or {}).get("repository") or {}
    return {
        number: sentence
        for number in numbers
        if (row := issues.get(f"i{number}")) and (title := row.get("title"))
        # An old timing complaint would read as a new measurement in the live list.
        and not ISSUE_SYMPTOM.search(title) and (sentence := plain_sentence(title))
    }


def add_live_today(floor, snapshot, api, repo):
    captured = instant(floor["generated_at"])
    today = captured.astimezone(PACIFIC).date()
    pulls = {pull["number"]: pull for pull in snapshot.get("pulls", [])}
    failures = snapshot.get("live_result_failures", {})
    rows = []
    issue_numbers = set()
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
        copy = pull.get("reader_copy") or {}
        rows.append((change, copy, pull["files"]))
        if not (copy.get("ship") or copy.get("reader")):
            issue_numbers.update(copy.get("issues", []))
    titles = issue_copy(api, repo, issue_numbers)
    for change, copy, files in rows:
        linked = next(
            (titles[number] for number in copy.get("issues", []) if number in titles),
            None,
        )
        text = (
            copy.get("ship")
            or copy.get("reader")
            or linked
            or copy.get("headline")
            or area_text(files)
        )
        change["live_today"] = {"text": text}
