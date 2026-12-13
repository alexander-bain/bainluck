"""Deterministic links from the supplied, screened snapshot. No name inference."""

from __future__ import annotations
from collections import defaultdict
import re
import unicodedata
from datetime import date

_ROLE = re.compile(
    r"^(?:will\s+)?(?:the\s+)?(.{2,90}?)\s+(?:will\s+)?(?:have|score|record|win|make|advance|play|finish|qualify|reach|attend|retire|be|appear|perform|get|release|announce|run|launch|pass|earn|sign|lead|host|trade|debut|complete|declare|start|hit|close|surpass|resign|rank|visit|drop|out|return|join|retire)\b",
    re.I,
)
_BAD = re.compile(
    r"\b(?:vs|versus|and|or|against|either|both|who|which|any|none|other|everyone|someone|what|no|yes|winner|field|draw|tie|to be determined)\b|[/&+]|\.{2}|…",
    re.I,
)
# The supplied seed flattens affiliations, headquarters and geopolitical
# ties. It does not preserve claim status and validity intervals. Even a
# single P159 or P17 value can be historical or deprecated. Require a future
# as-of projection before using any of those fields, including indirect ones.
_ALLOWED = {
    "birthplace": {"P19"},
    "educated_at": {"P69"},
    "occupation": {"P106"},
    "creators": {"P50", "P57", "P58", "P86", "P170", "P175"},
    "main_cast": {"P161"},
    "year": {"P577"},
    "height_cm": {"P2048"},
    "date_of_birth": {"P569"},
}
_ANCHOR = re.compile(
    r"^(.{3,70}?)(?:'s|’s)?\s*(?::\s*(?:next team|retirement|record)|(?:next team|debut date)\b)",
    re.I,
)


def norm(name: str) -> str:
    return " ".join(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", name).casefold())
    )


def evidence(entity: dict) -> list[dict]:
    """Only explicit facts. Never fill missing attributes from names or images."""
    qid = entity["wikidata_id"]
    out = []
    for field, item in sorted(entity.get("facts", {}).items()):
        if field not in _ALLOWED:
            continue
        for v in item if isinstance(item, list) else [item]:
            if (
                not isinstance(v, dict)
                or v.get("pid") not in _ALLOWED[field]
                or v.get("rank", "normal") not in {"normal", "preferred"}
                or v.get("deprecated")
                or v.get("end") is not None
            ):
                continue
            label = v.get("label") or v.get("value")
            if not label or re.fullmatch(r"Q\d+", str(label)):
                continue
            attr = field
            if field == "date_of_birth":
                if v.get("precision", 0) < 9 or not re.match(
                    r"^\d{4}(?:-|$)", str(label)
                ):
                    continue
                attr = "birth_year"
                label = str(label)[:4]
            if attr == "height_cm" and not (
                isinstance(label, (int, float)) and 0 < label < 300
            ):
                continue
            key = str(v.get("id") or label)
            out.append(
                {
                    "property": attr,
                    "value": str(label),
                    "key": key,
                    "entity": qid,
                    "via": v.get("via"),
                    "name": entity["label"],
                    "recorded": entity.get("recorded"),
                    "start": v.get("start"),
                    "source": "https://www.wikidata.org/wiki/" + qid + "#" + v["pid"],
                }
            )
            if attr == "birth_year" and v.get("precision") == 11:
                raw = str(v["value"])
                try:
                    stamp = date.fromisoformat(raw)
                except ValueError:
                    continue
                if stamp.isoformat() == raw:
                    out[-1]["day"] = raw
    return out


def _role(title: str, category: str) -> tuple[str, str | None]:
    if category in {"basketball", "football", "soccer", "hockey", "baseball"}:
        team = re.match(
            r"^Will the (.{4,70}?) record [\d.]+[+]? (?:points|wins)\b", title, re.I
        )
        if team:
            return team[1], "team"
        team = re.match(
            r"^(?:Will )?(?:the )?(.{4,70}?) (?:win total|be relegated|qualify for|stay up|be promoted|make the playoffs)\b",
            title,
            re.I,
        )
        if team:
            return team[1], "team"
        athlete = re.match(
            r"^Will (.{4,70}?) (?:start|finish|rank|appear|lead|play|have|score|record|get|be) .{0,60}\b(?:quarterback|receiving|rushing|receptions|touchdowns|passing yards|assists|rebounds|goals)\b",
            title,
            re.I,
        )
        if athlete:
            return athlete[1], "person"
    if category in {"tech", "economics"}:
        owner = re.match(
            r"^(?:will )?(.{2,65}?)['’]s? (?:revenue|sales|earnings|market cap|stock|share price|quarterly|operating income|net income|profit)\b",
            title,
            re.I,
        )
        if owner:
            return owner[1], "organisation"
        company = re.match(
            r"^(?:Will )?(?:the )?(.{2,65}?)\s+(?:\((?-i:[A-Z][A-Z.]{0,7})\)|IPO\b|capex\b|headcount\b|gross (?:margin|profit)\b|total revenue\b|announce[sd]? (?:an? )?(?:stock|buyback|merger)\b|default on\b|fail to (?:report|meet)\b)",
            title,
            re.I,
        )
        if company:
            return company[1], "organisation"
    if category in {"politics", "geopolitics", "tech", "entertainment", "legal"}:
        person = re.match(
            r"^(?:Will )?(.{4,58}?)\s+(?:publicly\b|drop(?:s)? out\b|leave(?:s)? office\b|resign(?:s)?\b|be impeached\b|announc(?:e|es|ed) (?:as|a run|a bid)\b|receiv(?:e|es) (?:a|the)\b|visit(?:s)?\b|be elected\b)",
            title,
            re.I,
        )
        if person:
            return person[1], "person"
    if category in {"entertainment", "tech", "economics"}:
        release = re.match(
            r"^(?:when )?will (.{3,65}?) (?:release|launch|announce|unveil|publish)\b",
            title,
            re.I,
        )
        if release:
            return release[1], None
    a = _ANCHOR.match(title)
    if a:
        return a[1], "person"
    company = re.fullmatch(
        r"(?:Will )?(.{3,58}?) \([A-Z.]{1,8}\) (?:hit|close|reach|announce) .+", title
    )
    if company and category in {"tech", "economics"}:
        return company[1], "organisation"
    match = _ROLE.match(title)
    if match:
        name = match[1].strip(' "“”')
        rest = title[match.end(1) :].lower()
        if category in {"hockey", "basketball", "soccer", "football", "baseball"}:
            if re.search(
                r"(?:passing|rushing|receiving|touchdowns?|goals?|points?|retire|receptions?|all.star|traded|assists?|rebounds?|yards?)\b",
                rest,
            ):
                return name, "person"
            if re.search(
                r"playoffs?|relegat|conference|world series|division|league phase|final four|qualify|round of|stanley cup|nba finals|seed in",
                rest,
            ):
                return name, "team"
        if "nominated" in rest:
            return name, (
                "person"
                if re.search(r"\b(actor|actress|director)\b", rest)
                else "creative_work"
            )
        if re.search(r"\bbe acquired\b", rest):
            return name, "organisation"
        if re.search(r"release an album|release a song|perform at|retire", rest):
            return name, "person"
        if "rotten tomatoes" in rest:
            return name, "creative_work"
        if category in {
            "politics",
            "geopolitics",
            "entertainment",
            "football",
            "basketball",
            "soccer",
            "hockey",
            "baseball",
            "tech",
            "economics",
        }:
            return name, None
    return "", None


class Registry:
    """Exact labels only. A screened alias is scoped to that exact row and role."""

    def __init__(self, entities: list[dict], links: list[dict]):
        self.by_id = {}
        self.by_name = defaultdict(set)
        self.confirmed = defaultdict(set)
        self.facts = {}
        for ent in entities:
            q = ent["wikidata_id"]
            if not ent.get("label") or not re.fullmatch(r"Q\d+", str(q)):
                continue
            if q in self.by_id:
                raise ValueError("duplicate entity")
            self.by_id[q] = ent
            self.by_name[norm(ent["label"])].add(q)
            self.facts[q] = evidence(ent)
        # One record can list two different schools with the same printed name.
        # Even an exact intersection with a second record would then be unsafe.
        # Other records can reveal the collision, so check the entire index.
        # No locality is supplied to readers. Withhold every affected relation.
        labels = defaultdict(set)
        for facts in self.facts.values():
            for fact in facts:
                if re.fullmatch(r"Q\d+", fact["key"]):
                    labels[fact["property"], norm(fact["value"])].add(fact["key"])
        confused = {name for name, ids in labels.items() if len(ids) > 1}
        for q, facts in self.facts.items():
            self.facts[q] = [
                fact
                for fact in facts
                if (fact["property"], norm(fact["value"])) not in confused
            ]
        for link in links:
            if link.get("status") != "sure" or link["wikidata_id"] not in self.by_id:
                continue
            for s in link["surfaces"]:
                sig = (link["market_id"], link["market_name"], link["role"], norm(s))
                self.confirmed[sig].add(link["wikidata_id"])

    def find(
        self, row: dict, text: str, role: str, kind: str | None = None
    ) -> dict | None:
        if not text or _BAD.search(text) or not any(c.isalpha() for c in text):
            return None
        name = norm(text)
        if len(name) < 3:
            return None
        ids = self.confirmed.get((row["id"], row["name"], role, name), set())
        label_ids = self.by_name.get(name, set())
        compatible = [
            q for q in ids | label_ids if not kind or self.by_id[q]["kind"] == kind
        ]
        if len(compatible) != 1:
            return None
        q = compatible[0]
        ent = self.by_id[q]
        if (
            ent["kind"] == "person"
            and row.get("category") in {"legal", "politics", "geopolitics"}
            and name != norm(ent["label"])
        ):
            return None
        if (
            role == "option"
            and ent["kind"] in {"person", "creative_work", "organisation"}
            and name != norm(ent["label"])
        ):
            return None
        if (
            role == "option"
            and ent["kind"] == "person"
            and row.get("category") in {"legal", "politics", "geopolitics"}
        ):
            # A same-name candidate is insufficient evidence for an office.
            return None
        if ent["kind"] == "creative_work" and name != norm(ent["label"]):
            return None
        if ent.get("link_confidence") != "sure":
            return None
        sport = {
            "soccer": "association football",
            "basketball": "basketball",
            "baseball": "baseball",
            "football": "american football",
            "hockey": "ice hockey",
        }.get(row.get("category"))
        if ent["kind"] in {"person", "team"} and sport:
            typ = "type" if ent["kind"] == "team" else "occupation"
            clues = " ".join(
                str(x.get("label") or "") for x in ent.get("facts", {}).get(typ, [])
            ).casefold()
            if sport not in clues:
                return None
            if ent["kind"] == "person":
                # A retired player can share an active player's full name
                # and occupation. Hold outlying career spans for a separate
                # roster check. A plausible span alone never establishes a link.
                end = str(row.get("end") or "")[:4]
                years = [
                    f["value"] for f in self.facts[q] if f["property"] == "birth_year"
                ]
                if end.isdigit() and any(int(end) - int(y) > 45 for y in years):
                    return None
            if ent["kind"] == "team" and row.get("type") == "event":
                desc = (ent.get("description") or "").casefold()
                if "ncaab" in row.get("league", "") and (
                    ("women" in desc) != ("wncaab" in row["league"])
                    or "men" not in desc
                ):
                    return None
        if ent["kind"] == "person" and len(name.split()) < 2:
            return None
        if ent["kind"] in {"place", "event_concept", "competition"}:
            return None
        if kind is not None and ent["kind"] != kind:
            return None
        if q not in ids:
            if (
                not kind
                or len(name.split()) < 2
                or ent.get("link_confidence") != "sure"
            ):
                return None
            if ent["kind"] not in {"team", "person"}:
                return None
            if role != "event" and not (
                role == "title"
                and sport
                and kind in {"team", "person"}
                and len(name.split()) >= 2
            ):
                return None
        return {
            "qid": q,
            "label": ent["label"],
            "kind": ent["kind"],
            "surface": text,
            "role": role,
            "basis": "screened seed surface" if q in ids else "exact typed label",
            "facts": self.facts[q],
        }

    def identify(self, row: dict) -> dict:
        cat = row.get("category", "")
        record = {"id": row["id"], "ref": row["ref"], "subject": None, "options": {}}
        if row.get("type") == "event":
            record["reason"] = "matchup"
            kind = (
                "team"
                if cat in {"basketball", "football", "soccer", "hockey", "baseball"}
                else None
            )
            for name in row["sides"]:
                if kind and (v := self.find(row, name, "event", kind)):
                    record["options"][name] = v
            return record
        name, kind = _role(row["name"], cat)
        if name:
            hit = self.find(row, name, "title", kind)
            if hit:
                record["subject"] = hit
        if record["subject"]:
            record["reason"] = "one supported subject"
        elif (
            row["category"] == "politics"
            and not name
            and not re.match(r"^(?:will|does|can|is)\b", row["name"], re.I)
            and re.search(
                r"\b(?:district|house|senate|assembly|parliament|court|governor|mayor|presidential|election)\b.*\b(?:winner|winner of|race|election)\b",
                row["name"],
                re.I,
            )
            and len(
                {
                    norm(o["name"])
                    for o in row["options"]
                    if norm(o["name"]) not in {"", "yes", "no", "other"}
                }
            )
            >= 2
        ):
            record["reason"] = "office contest without a named protagonist"
        elif not name and (
            re.match(
                r"^(?:who (?:will|wins|takes)|which (?:player|team|party|candidate|country|film|company) (?:will|wins|takes))\b",
                row["name"],
                re.I,
            )
            or re.search(r"\bvs\.?\s+", row["name"], re.I)
            and not re.match(r"^will\b", row["name"], re.I)
        ):
            record["reason"] = "open contest"
        elif (
            len(row["options"]) > 2
            and not name
            and not re.match(
                r"^(?:will|when|how|does|what (?:date|price|time|year))\b",
                row["name"],
                re.I,
            )
            and not any(re.search(r"\d", o["name"]) for o in row["options"])
        ):
            record["reason"] = "field with multiple options"
        else:
            record["reason"] = "unresolved"
        for opt in row["options"]:
            if entity := self.find(row, opt["name"], "option"):
                record["options"][opt["name"]] = entity
        return record
