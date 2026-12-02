"""Plain descriptions for each builder's day, derived from floor data."""

from model import PACIFIC, instant
from ship_summary import area_text
from signals import is_test_file, on_floor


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
        if not pull:
            continue
        copy = (pull.get("reader_copy") or {}) if pull.get("title_trusted") else {}
        files = pull.get("files") or []
        if files and all(is_test_file(file) for file in files):
            change["reader_summary"] = "This change updates the tests."
            continue
        if any("movers" in file.lower() for file in files):
            fallback = "This change is for the list of what moved most."
        elif files and all(file.startswith(("docs/", ".github/")) for file in files):
            fallback = "This change updates how the project is run."
        else:
            fallback = area_text(files)
        change["reader_summary"] = copy.get("reader") or copy.get("ship") or fallback
