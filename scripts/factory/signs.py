"""Records for the injury sign and the engineer's clipboard."""

from http.client import HTTPException
import re

from model import instant
from signals import BYLINE, TRUSTED, on_floor

WRONG_NUMBER_LABEL = "wrong-on-screen"
WRONG_NUMBER_ISSUES = """issues(first:50,after:$reportCursor,filterBy:{labels:["wrong-on-screen"]}) {
    totalCount pageInfo { hasNextPage endCursor }
    nodes { number state timelineItems(last:10,itemTypes:[LABELED_EVENT]) {
        pageInfo { hasPreviousPage }
        nodes { ... on LabeledEvent { createdAt label { name } } }
    } }
}"""


def switched_off(comments, since):
    found = []
    for comment in comments:
        if comment.get("author_association") not in TRUSTED:
            continue
        if instant(comment["created_at"]) < instant(since):
            continue
        for raw in comment.get("body", "").splitlines():
            line = raw.strip()
            byline = BYLINE.match(line)
            if byline and byline[1]:
                line = line[byline.end() :]
            if re.match(r"^switched off\b", line.lstrip("* "), re.I):
                found.append(
                    {
                        "kind": "switched-off",
                        "number": comment["id"],
                        "at": comment["created_at"],
                    }
                )
                break
    return found


def wrong_numbers(api, repository):
    """Read each currently labelled issue, including closed reports."""
    if repository is None:
        return None
    try:
        page = repository["issues"]
        total = page["totalCount"]
        issues = {}
        cursors = set()
        while True:
            for issue in page["nodes"]:
                issues[issue["number"]] = issue
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]
            if not cursor or cursor in cursors:
                return None
            cursors.add(cursor)
            response = api.request("graphql", {
                "query": 'query($reportCursor:String) {repository(owner:"alexander-bain",name:"bainluck") {'
                + WRONG_NUMBER_ISSUES + "}}",
                "variables": {"reportCursor": cursor},
            })
            if response.get("errors"):
                return None
            page = response["data"]["repository"]["issues"]
            if page["totalCount"] != total:
                return None
        if len(issues) != total:
            return None

        events = []
        for number, issue in issues.items():
            timeline = issue["timelineItems"]
            marked = [event["createdAt"] for event in timeline["nodes"]
                      if (event.get("label") or {}).get("name") == WRONG_NUMBER_LABEL]
            if not marked and timeline["pageInfo"]["hasPreviousPage"]:
                # The label can be older than the issue's ten newest label events.
                marked = [event["created_at"] for event in api.pages(f"issues/{number}/events")
                          if event["event"] == "labeled"
                          and (event.get("label") or {}).get("name") == WRONG_NUMBER_LABEL]
            if not marked or issue["state"] not in ("OPEN", "CLOSED"):
                return None
            events.append({"kind": "wrong-number", "number": number, "at": max(marked, key=instant)})
        return {"open": sum(issue["state"] == "OPEN" for issue in issues.values()), "events": events}
    except (OSError, HTTPException, ValueError, KeyError, TypeError, RuntimeError):
        return None


def add_signs(floor, snapshot, previous):
    if source := snapshot.get("injury_source"):
        prior = previous.get("injury_clock") or {}
        reports = source["wrong_numbers"]
        events = {
            (event["kind"], event["number"]): event
            for event in [
                *(event for event in prior.get("events", []) if event["kind"] == "switched-off"),
                *source["switches"],
                *(reports["events"] if reports is not None else []),
            ]
            if instant(event["at"]) <= instant(floor["generated_at"])
        }
        floor["injury_clock"] = {
            "from": source["from"],
            "available": reports is not None,
            **({"open_reports": reports["open"]} if reports is not None else {}),
            "events": sorted(
                events.values(),
                key=lambda event: (
                    instant(event["at"]),
                    event["kind"],
                    event["number"],
                ),
            ),
        }
    prior_changes = {(c["number"], c["line"]): c for c in previous.get("changes", [])}
    for change in floor["changes"]:
        old = prior_changes.get((change["number"], change["line"]), {})
        first = old.get("bench_seen_at")
        if not first and old.get("station") == "Write" and on_floor(old):
            first = previous["generated_at"]
        if not first and change["station"] == "Write" and on_floor(change):
            first = floor["generated_at"]
        if first:
            change["bench_seen_at"] = first
