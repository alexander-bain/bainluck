"""Plain descriptions for each builder's day, derived from floor data."""

import re

from model import PACIFIC, instant
from ship_summary import plain_sentence
from signals import on_floor

DOTTED_INITIALS = re.compile(r"\b(?:[A-Z]\.){2,}(?=\s|$|[,:;!?)])")
INTERNAL_MARKS = re.compile(
    r"[/#]|(?<!\w)\.[a-z][\w.-]*|\b[\w-]+\.[a-z][\w-]*\b|"
    r"\b(?:Makefile|Dockerfile|Procfile|README)\b",
    re.I,
)
GENERIC_COPY = re.compile(
    r"^(?:A change to\b|This change (?:updates the tests|updates how the project is run|"
    r"is for the list of what moved most)\.?$)",
    re.I,
)


def add_builder_summaries(floor, snapshot):
    today = instant(floor["generated_at"]).astimezone(PACIFIC).date()
    pulls = {pull["number"]: pull for pull in snapshot["pulls"]}
    for change in floor["changes"]:
        writing = change["station"] == "Write" and on_floor(change)
        shipped = (
            change["station"] == "Live"
            and instant(change["live_at"]).astimezone(PACIFIC).date() == today
        )
        if change["builder"] == "Other" or not (writing or shipped):
            continue
        pull = pulls.get(change["number"])
        if not pull or not pull.get("title_trusted"):
            continue
        copy = (pull.get("reader_copy") or {}).get("reader")
        if not isinstance(copy, str):
            continue
        if INTERNAL_MARKS.search(DOTTED_INITIALS.sub("", copy)) or GENERIC_COPY.match(copy.strip()):
            continue
        if sentence := plain_sentence(copy):
            change["reader_summary"] = sentence
