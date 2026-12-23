"""Which half of the iPhone test classes a night runs (#14412).

The whole suite needs about 100 minutes of tests and a hosted night has about 50, so the second
half of the alphabet never ran. A night now runs one half: the first on even days of the year, the
second on odd ones (UTC, like the schedule). The classes are read from the Swift files at run time,
so a new class lands in one of the halves without anybody listing it. If they cannot be read, the
night runs everything, as before, and its log says so.
"""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re

TARGET = "BainLuckTests"
NAMES = {1: "first", 2: "second"}
_WORDS = r"(?:@\w+(?:\([^)]*\))?\s+|(?:public|open|internal|final|nonisolated|override)\s+)*"
_CLASS = re.compile(rf"{_WORDS}class\s+(\w+)\s*:\s*(?:\w+\.)*(\w+)")
_EXTENSION = re.compile(rf"{_WORDS}extension\s+(\w+)")
_OTHER_TYPE = re.compile(rf"{_WORDS}(?:struct|enum|actor|protocol|class)\s+\w+")
_TEST = re.compile(rf"\s+{_WORDS}func\s+test\w*\s*\(")
_LOOKS_LIKE_ONE = re.compile(r"[^/\"]*\bclass\s+(\w+)[^{\"]*:[^{\"]*\bXCTestCase\b")
_CONDITION = re.compile(r"\s*#(if|elseif|else|endif)\b\s*([^/]*)")
_MAC_ONLY = {"os(macOS)", "canImport(AppKit)", "targetEnvironment(macCatalyst)", "!os(iOS)"}
_PHONE_ONLY = {"os(iOS)", "canImport(UIKit)", "!os(macOS)"}


def phone_lines(source):
    """The lines an iPhone build compiles, as far as Mac or iPhone decides it."""
    blocks = []  # for every open #if: is this branch compiled, and is its #else
    for line in source.splitlines():
        mark = _CONDITION.match(line)
        if mark is None:
            if all(compiled for compiled, _ in blocks):
                yield line
        elif mark[1] == "if":
            condition = mark[2].strip()
            blocks.append((condition not in _MAC_ONLY, condition not in _PHONE_ONLY))
        elif mark[1] == "endif":
            blocks = blocks[:-1]
        elif blocks:
            blocks[-1] = (blocks[-1][1], blocks[-1][1])


def read_classes(folder):
    """Every test class with its number of tests, and the names this cannot read as one."""
    base, tests, seen = {}, defaultdict(int), set()
    for path in sorted(Path(folder).rglob("*.swift")):
        owner = None
        for line in phone_lines(path.read_text(encoding="utf-8", errors="replace")):
            found = _CLASS.match(line)
            if found:
                owner = found[1]
                base[owner] = found[2]
            elif _EXTENSION.match(line):
                owner = _EXTENSION.match(line)[1]
            elif _OTHER_TYPE.match(line):
                owner = None
            elif owner and _TEST.match(line):
                tests[owner] += 1
            maybe = _LOOKS_LIKE_ONE.match(line)
            if maybe:
                seen.add(maybe[1])
    classes = {}
    for name in base:
        chain, above = [], name
        while above in base and above not in chain:
            chain.append(above)
            above = base[above]
        count = sum(tests[one] for one in chain)
        if above == "XCTestCase" and count:
            classes[name] = count
    return classes, sorted(seen - set(base))


def split(classes):
    """Two lists in alphabetical order, each with about half of the tests."""
    names, first, so_far = sorted(classes), [], 0
    for name in names:
        if 2 * so_far >= sum(classes.values()):
            break
        first.append(name)
        so_far += classes[name]
    return first, names[len(first) :]


def tonight(folder, setting, day):
    """What this night runs: ``half`` is None when it is everything."""
    classes, unread = read_classes(folder)
    halves = split(classes)
    if setting == "all" or not all(halves):
        why = "asked for by hand" if setting == "all" else f"no two halves of classes in {folder}"
        return {"half": None, "text": f"This night: all test classes ({why})."}, []
    half = int(setting) if setting else (1 if day % 2 == 0 else 2)
    names = halves[half - 1]
    text = (
        f"This night: the {NAMES[half]} half of the test classes, {len(names):,} of {len(classes):,} "
        f"({sum(classes[name] for name in names):,} of {sum(classes.values()):,} tests), "
        f"from {names[0]} to {names[-1]}."
    )
    if unread:
        text += f" In neither half, because this script cannot read them: {', '.join(unread)}."
    part = {"half": half, "classes": len(names), "of_classes": len(classes)}
    return {**part, "from": names[0], "to": names[-1], "text": text}, names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tests", required=True, type=Path, help="the folder with the Swift tests")
    parser.add_argument("--setting", default="", choices=["", "1", "2", "all"], help="for a run by hand")
    parser.add_argument("--day", type=int, default=datetime.now(timezone.utc).timetuple().tm_yday)
    parser.add_argument("--only", required=True, type=Path, help="gets one test identifier a line")
    parser.add_argument("--part", required=True, type=Path, help="gets what this night runs, as JSON")
    args = parser.parse_args()
    part, names = tonight(args.tests, args.setting, args.day)
    args.only.write_text("".join(f"{TARGET}/{name}\n" for name in names))
    args.part.write_text(json.dumps(part, indent=2) + "\n")
    print(part["text"])


if __name__ == "__main__":
    main()
