"""Deterministic links from the supplied, screened snapshot. No name inference."""

from __future__ import annotations
from collections import defaultdict
import re
import unicodedata

_ROLE = re.compile(
    r"^(?:will\s+)?(?:the\s+)?(.{2,90}?)\s+(?:will\s+)?(?:have|score|record|win|make|advance|play|finish|qualify|reach|attend|retire|be|appear|perform|get|release|announce|run|launch|pass|earn|sign|lead|host|trade|debut|complete|declare|start|hit|close|surpass|resign|rank|visit|drop|out|return|join|retire)\b",
    re.I,
)
_BAD = re.compile(
    r"\b(?:vs|versus|and|or|against|either|both|who|which|any|none|other|everyone|someone|what|no|yes|winner|field|draw|tie|to be determined)\b|[/&+]|\.{2}|…",
    re.I,
)
_ALLOWED = {
    "birthplace_city": "birth city",
    "birthplace_state": "birth region",
    "birthplace": "birthplace",
    "educated_at": "school",
    "current_team": "team in the record",
    "current_league": "league in the record",
    "league": "league",
    "headquarters_city": "headquarters city",
    "headquarters_state": "headquarters region",
    "occupation": "occupation",
    "creators": "creator",
    "main_cast": "cast member",
    "country": "country",
    "year": "release year",
    "height_cm": "recorded height in cm",
    "in_state": "region",
    "headquarters": "headquarters",
    "in_city": "city",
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
        if field not in _ALLOWED and field != "date_of_birth":
            continue
        for v in item if isinstance(item, list) else [item]:
            if not isinstance(v, dict) or not re.fullmatch(
                r"P\d+", str(v.get("pid", ""))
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
            if attr == "country" and entity["kind"] == "person":
                attr = "citizenship"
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
                    "source": "https://www.wikidata.org/wiki/" + qid + "#" + v["pid"],
                }
            )
    return out


def _role(title: str, category: str) -> tuple[str, str | None]:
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
            if role != "event" and not row.get("allow_exact", False):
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
            if hit and hit["basis"] == "screened seed surface":
                record["subject"] = hit
        if record["subject"]:
            record["reason"] = "one supported subject"
        elif (
            re.search(
                r"\b(?:state house|state senate|house(?: of delegates)? district|senate district)\b",
                row["name"],
                re.I,
            )
            and row["category"] == "politics"
        ):
            record["reason"] = "office contest without a named protagonist"
        elif len(row["options"]) > 2 and not name:
            record["reason"] = "field with multiple options"
        else:
            record["reason"] = "unresolved"
        for opt in row["options"]:
            if entity := self.find(row, opt["name"], "option"):
                record["options"][opt["name"]] = entity
        return record
