#!/usr/bin/env python3
"""Read or apply the #14743 dates on Bain Luck's Gantt board."""

import argparse
from dataclasses import dataclass
from datetime import date
import json
import os
import re
import subprocess
import sys


OWNER = "alexander-bain"
REPOSITORY = "bainluck"
SOURCE_ISSUE = 14743
PROJECT_NUMBER = 2  # Nov 2026 launch, the project with the Gantt Chart view.
TOKEN_NAME = "BOARD_DATES_TOKEN"
START = "<!-- board-dates:start -->"
END = "<!-- board-dates:end -->"
DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
ROW = re.compile(
    rf"#([1-9][0-9]*)\s*\|\s*start=({DATE}|-)\s*\|\s*target=({DATE})"
    r"\s*\|\s*owner=([^|]+)\|\s*(.+)"
)


@dataclass(frozen=True)
class Row:
    number: int
    start: str | None
    target: str


@dataclass(frozen=True)
class Card:
    url: str
    item_id: str | None = None
    start: str | None = None
    target: str | None = None


def parse_rows(body: str) -> list[Row]:
    lines = [line.strip() for line in body.splitlines()]
    if lines.count(START) != 1 or lines.count(END) != 1:
        raise ValueError(
            "Expected one board-dates:start and one board-dates:end marker"
        )
    first, last = lines.index(START), lines.index(END)
    block = [(i + 1, lines[i]) for i in range(first + 1, last) if lines[i]]
    if block and re.fullmatch(r"```[A-Za-z0-9_-]*", block[0][1]):
        if len(block) < 2 or block[-1][1] != "```":
            raise ValueError("Unclosed code fence in the board-dates block")
        block = block[1:-1]
    if not block:
        raise ValueError("The board-dates block has no rows")

    rows = []
    seen = set()
    for line_number, line in block:
        match = ROW.fullmatch(line)
        if match is None or not match[4].strip() or not match[5].strip():
            raise ValueError(f"Malformed board-dates row on issue line {line_number}")
        number = int(match[1])
        if number in seen:
            raise ValueError(f"Duplicate issue #{number} on issue line {line_number}")
        try:
            start = (
                None if match[2] == "-" else date.fromisoformat(match[2]).isoformat()
            )
            target = date.fromisoformat(match[3]).isoformat()
        except ValueError as error:
            raise ValueError(
                f"Invalid date for #{number} on issue line {line_number}"
            ) from error
        seen.add(number)
        rows.append(Row(number, start, target))
    return rows


def gh(*args: str, token: str | None = None, stdin: str | None = None) -> str:
    env = os.environ.copy()
    env.pop(TOKEN_NAME, None)
    if token:
        env["GH_TOKEN"] = token
    try:
        result = subprocess.run(
            ["gh", *args],
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("GitHub CLI request timed out") from error
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip() or f"GitHub CLI exited {result.returncode}"
        )
    return result.stdout


def graphql(query: str, token: str | None, **variables: str | int) -> dict:
    payload = json.dumps({"query": query, "variables": variables})
    result = json.loads(
        gh("api", "graphql", "--input", "-", token=token, stdin=payload)
    )
    if result.get("errors") or not result.get("data"):
        raise RuntimeError(f"Incomplete GraphQL response: {result.get('errors')}")
    return result["data"]


def project_fields(token: str | None) -> tuple[str, dict[str, str]]:
    data = graphql(
        """query($owner: String!, $number: Int!) {
          user(login: $owner) { projectV2(number: $number) {
            id fields(first: 100) {
              pageInfo { hasNextPage }
              nodes { ... on ProjectV2FieldCommon { id name dataType } }
            }
          } }
        }""",
        token,
        owner=OWNER,
        number=PROJECT_NUMBER,
    )
    project = (data["user"] or {}).get("projectV2")
    if not project or project["fields"]["pageInfo"]["hasNextPage"]:
        raise RuntimeError(
            f"Cannot read the complete field list for Project {PROJECT_NUMBER}"
        )
    fields = {}
    for name in ("Start", "Target"):
        matches = [
            field["id"]
            for field in project["fields"]["nodes"]
            if field["name"] == name and field["dataType"] == "DATE"
        ]
        if len(matches) != 1:
            raise RuntimeError(
                f"Project {PROJECT_NUMBER} must have one {name} date field"
            )
        fields[name] = matches[0]
    return project["id"], fields


def read_card(number: int, project_id: str, token: str | None) -> Card:
    data = graphql(
        """query($owner: String!, $repo: String!, $number: Int!) {
          repository(owner: $owner, name: $repo) { issue(number: $number) {
            url
            projectItems(first: 100, includeArchived: true) {
              pageInfo { hasNextPage }
              nodes {
                id isArchived project { id }
                start: fieldValueByName(name: "Start") { ... on ProjectV2ItemFieldDateValue { date } }
                target: fieldValueByName(name: "Target") { ... on ProjectV2ItemFieldDateValue { date } }
              }
            }
          } }
        }""",
        token,
        owner=OWNER,
        repo=REPOSITORY,
        number=number,
    )
    issue = (data["repository"] or {}).get("issue")
    if not issue or issue["projectItems"]["pageInfo"]["hasNextPage"]:
        raise RuntimeError(f"Cannot read all project memberships for #{number}")
    items = [
        item
        for item in issue["projectItems"]["nodes"]
        if item["project"]["id"] == project_id
    ]
    if not items:
        return Card(issue["url"])
    if len(items) != 1 or items[0]["isArchived"]:
        raise RuntimeError(
            f"#{number} has duplicate or archived cards on Project {PROJECT_NUMBER}"
        )
    item = items[0]
    return Card(
        issue["url"],
        item["id"],
        (item["start"] or {}).get("date"),
        (item["target"] or {}).get("date"),
    )


def sync_rows(
    rows: list[Row], token: str | None, apply: bool, changed: list[int]
) -> None:
    project_id, fields = project_fields(token)
    before = []
    for row in rows:
        try:
            before.append(read_card(row.number, project_id, token))
        except (RuntimeError, ValueError) as error:
            raise RuntimeError(f"#{row.number} preflight failed: {error}") from error
    ending = "after" if apply else "requested"
    print(
        f"| Issue | Start before | Start {ending} | Target before | Target {ending} |",
        flush=True,
    )
    print("| --- | --- | --- | --- | --- |", flush=True)
    for row, card in zip(rows, before, strict=True):
        start, target = row.start or card.start, row.target
        if apply:
            item_id = card.item_id
            try:
                if item_id is None:
                    item = gh(
                        "project",
                        "item-add",
                        str(PROJECT_NUMBER),
                        "--owner",
                        OWNER,
                        "--url",
                        card.url,
                        "--format",
                        "json",
                        token=token,
                    )
                    item_id = json.loads(item)["id"]
                for name, old, new in (
                    ("Start", card.start, row.start),
                    ("Target", card.target, target),
                ):
                    if new is not None and old != new:
                        gh(
                            "project",
                            "item-edit",
                            "--id",
                            item_id,
                            "--project-id",
                            project_id,
                            "--field-id",
                            fields[name],
                            "--date",
                            new,
                            token=token,
                        )
                updated = read_card(row.number, project_id, token)
            except (RuntimeError, ValueError) as error:
                raise RuntimeError(
                    f"#{row.number} update or readback failed: {error}"
                ) from error
            if (updated.item_id, updated.start, updated.target) != (
                item_id,
                start,
                target,
            ):
                raise RuntimeError(
                    f"#{row.number} readback mismatch. Expected Start {start}, Target {target}. "
                    f"Read Start {updated.start}, Target {updated.target}."
                )
            if updated != card:
                changed.append(row.number)
            start, target = updated.start, updated.target
        print(
            f"| #{row.number} | {card.start or '—'} | {start or '—'} | {card.target or '—'} | {target} |",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="write dates and verify them on the board"
    )
    parser.add_argument(
        "--post-summary",
        action="store_true",
        help="post one workflow result on the source issue",
    )
    args = parser.parse_args()
    if args.post_summary and not args.apply:
        parser.error("--post-summary requires --apply")

    token = os.environ.get(TOKEN_NAME)
    endpoint = f"repos/{OWNER}/{REPOSITORY}/issues/{SOURCE_ISSUE}"
    changed: list[int] = []
    failure = None
    try:
        if args.post_summary and not token:
            raise RuntimeError(f"Missing repository secret {TOKEN_NAME}")
        source = gh("api", endpoint, "--jq", ".body")
        sync_rows(parse_rows(source), token, args.apply, changed)
    except (RuntimeError, ValueError, OSError) as error:
        failure = str(error)

    summary = f"Board dates · {len(changed)} changed rows verified on Project {PROJECT_NUMBER}."
    if failure:
        summary += f" Stopped: {failure}"
    print(summary, file=sys.stderr if failure else sys.stdout, flush=True)
    if args.post_summary:
        gh(
            "api",
            f"{endpoint}/comments",
            "--method",
            "POST",
            "--input",
            "-",
            stdin=json.dumps({"body": summary}),
        )
    return int(failure is not None)


if __name__ == "__main__":
    sys.exit(main())
