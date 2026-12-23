"""Read-only, offline reconciliation of the December research export.

Only aggregate() returns publishable data. A matching import receipt establishes
file and recorded clock consistency, never independent first-save provenance.
The caller supplies a separately retained manifest digest. No path discovery,
warehouse updates, inference from row order, or publication of private rows.
"""

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from statistics import median

from tools.ranking.arena import read_turn

from .contract_keys import comparison_keys, contract_keys, shown_keys
from .exposure import choice_identity
from .grade_checks import _unique_keys, _utc
from .reconcile import _FUN_CHOICE_RAW_TO_CANON
from .split_guard import subject_keys

GRADES = ("great", "keep", "dull", "fix", "drop")
WAVES = ("w3", "w4", "w5", "w6", "w7", "w7b", "w8", "w9")
ROOT = "waves/w3_w9/"
BANK = "waves/w10_local_bank/"
TABLE = "tables/unlocks_v3__prospective_predictions_"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def index(rows, key):
    out = {}
    for r in rows:
        k = r[key]
        require(
            isinstance(k, str) and k.strip() and k not in out,
            "missing or duplicate identity",
        )
        out[k] = r
    return out


def parse(raw):
    return json.loads(raw, object_pairs_hook=_unique_keys)


class Files:
    def __init__(self, path, pin):
        root = Path(path).resolve(strict=True)
        require(
            not any((p / ".git").exists() for p in (root, *root.parents)),
            "private input must be outside git",
        )
        raw = (root / "MANIFEST.json").read_bytes()
        require(sha256(raw).hexdigest() == pin, "manifest changed")
        self.blobs = {}
        self.hashes = parse(raw)["sha256"]
        for name, digest in self.hashes.items():
            file = root / name
            require(
                file.resolve().is_relative_to(root)
                and file.is_file()
                and not file.is_symlink(),
                "invalid input path",
            )
            raw = file.read_bytes()
            require(sha256(raw).hexdigest() == digest, "file changed")
            self.blobs[name] = raw

    def __call__(self, name):
        raw = self.blobs[name]
        return (
            [parse(r) for r in raw.splitlines()]
            if name.endswith(".jsonl")
            else parse(raw)
        )


def answers(export, batch, faces):
    rows = index(export["rows"], "draft_id")
    require(
        export["batch_id"] == batch
        and len(rows) == export["count"]
        and rows.keys() == faces.keys(),
        "incomplete export",
    )
    require(
        all(
            x["set"] == batch and x["item_key"] == k and x["answer"] in GRADES
            for k, x in rows.items()
        ),
        "wrong answer binding",
    )
    return {k: x["answer"] for k, x in rows.items()}


def verify(key, blind, forecasts, receipt, stem, deck_hash, key_hash):
    batch = key["batch_id"]
    faces = index(blind["drafts"], "draft_id")
    entries = index(key["entries"], "draft_id")
    stamps = receipt["hashes"]
    imp = receipt["imports"][batch]
    check = receipt["readback_checks"][batch]
    require(
        blind["batch_id"] == batch == imp["receipt"]["batch_id"]
        and imp["http_status"] == check["http_status"] == 200
        and len(entries) == imp["receipt"]["count"] == len(forecasts)
        and check["count"] == 0
        and entries.keys() == faces.keys(),
        "receipt mismatch",
    )
    require(
        deck_hash == key["manifest_sha256"] == stamps[stem + "_blind_sha256"],
        "deck changed",
    )
    bound = stem + "_private_key_sha256" in stamps
    require(
        (bound and stamps[stem + "_private_key_sha256"] == key_hash)
        or (not bound and stem.startswith("w9_")),
        "unbound private key",
    )
    at = _utc(imp["imported_at_utc"])
    require(at <= _utc(check["checked_at_utc"]), "readback precedes import")
    predictions = {}
    index(forecasts, "target_key")
    for r in forecasts:
        meta = parse(r["meta_json"])
        k = meta["draft_id"]
        e = entries[k]
        combo = "combo_id" in e
        require(
            k not in predictions
            and r["batch_id"] == batch
            and r["manifest_sha256"] == deck_hash
            and _utc(r["frozen_at"]) < at
            and r["target_kind"] == ("combination" if combo else "single_atom")
            and r["target_key"] == e["combo_id" if combo else "atom_id"]
            and r["acquisition_arm"] == e["arm"]
            and all(
                e.get(col) == meta[col]
                for col in ("atom_ids", "probabilities")
                if col in meta
            ),
            "invalid pre-import binding",
        )
        predictions[k] = r
    return predictions, bound


def members(e):
    return tuple(e["atom_ids"]) if "atom_ids" in e else (e["atom_id"],)


@dataclass(repr=False)
class Card:
    wave: str
    kind: str
    entry: dict
    face: dict
    answer: str | None
    forecast: dict = field(default_factory=dict)
    key_bound: bool = False
    graded_at: str | None = None

    @property
    def control(self):
        arm = self.entry.get("arm", self.entry.get("acquisition_arm", "")).lower()
        return "control" in arm or "shuff" in arm

    @property
    def ids(self):
        return members(self.entry)


def cards(files):
    for prefix, suffix in (
        ("batch_1_singles", "singles-01"),
        ("batch_2_combos", "combos-01"),
        ("wave2_singles", "singles-02"),
        ("wave2_combos", "combos-02"),
        ("wave2_synergy", "synergy-03"),
    ):
        base = "waves/w1_w2/"
        key = files(base + prefix + "_private_key.json")
        stem = "label-drafts-research-" + suffix
        deck = files(base + stem + ".payload.json")
        faces = index(deck["drafts"], "draft_id")
        first = prefix.startswith("batch")
        if not first:
            require(key["batch_id"] == deck["batch_id"], "legacy batch mismatch")
        export = files(
            base + stem + ".grades.json" if first else ROOT + stem + ".ro_export.json"
        )
        grades = answers(export, deck["batch_id"], faces)
        saved = index(export["rows"], "draft_id")
        entries = index(key["entries"], "card_id")
        require(len(entries) == len(faces), "legacy count mismatch")
        for k, v in sorted(faces.items()):
            match = [i for i in entries if k.endswith(i)]
            require(len(match) == 1, "ambiguous legacy key")
            e = entries.pop(match[0])
            yield Card(
                "w1" if first else "w2",
                suffix.split("-")[0],
                e,
                v["card"],
                grades[k],
                graded_at=saved[k].get("graded_at"),
            )
    for wave in WAVES:
        receipt = files(ROOT + wave + "_staging_receipt.json")
        forecasts = files(TABLE + wave + ".jsonl")
        index(forecasts, "prediction_id")
        require(len(forecasts) == 100, "forecast count")
        for kind in ("discover", "combos"):
            stem = f"{wave}_{kind}_50"
            keyfile = ROOT + stem + "_private_key.json"
            deckfile = ROOT + stem + "_blind.json"
            key = files(keyfile)
            deck = files(deckfile)
            batch = key["batch_id"]
            faces = index(deck["drafts"], "draft_id")
            require(
                batch == "label-drafts-research-" + stem.replace("_", "-")
                and len(faces) == 50,
                "wrong batch",
            )
            preds, bound = verify(
                key,
                deck,
                [r for r in forecasts if r["batch_id"] == batch],
                receipt,
                stem,
                files.hashes[deckfile],
                files.hashes[keyfile],
            )
            grades, saved = {}, {}
            if wave != "w7":
                export = files(ROOT + batch + ".ro_export.json")
                grades = answers(export, batch, faces)
                saved = index(export["rows"], "draft_id")
            for e in sorted(key["entries"], key=lambda x: x["draft_id"]):
                k = e["draft_id"]
                yield Card(
                    wave,
                    kind,
                    e,
                    faces[k]["card"],
                    grades.get(k),
                    preds[k],
                    bound,
                    saved.get(k, {}).get("graded_at"),
                )


def local_bank(files):
    """Every bank revision is excluded, including replaced and unanswered rows."""
    for kind in ("combos", "discover"):
        initial = files(BANK + "w10_" + kind + "_50_local.json")
        require(initial["imported_to_grade"] is False, "unexpected bank status")
        yield from initial["cards"]
    for v in range(2, 6):
        wave = "w10_v" + str(v)
        forecasts = files(TABLE + ("w10" if v == 2 else wave) + ".jsonl")
        index(forecasts, "prediction_id")
        require(len(forecasts) == 100, "bank forecast count")
        for kind in ("combos", "discover"):
            stem = BANK + wave + "_" + kind + "_50"
            key = files(stem + "_private_key.json")
            path = stem + "_blind.json"
            deck = files(path)
            rows = index(key["entries"], "draft_id")
            require(
                key["manifest_sha256"] == files.hashes[path]
                and key["batch_id"] == deck["batch_id"]
                and rows.keys() == index(deck["drafts"], "draft_id").keys(),
                "bank changed",
            )
            predicted = {
                parse(x["meta_json"])["draft_id"]: x
                for x in forecasts
                if x["batch_id"] == key["batch_id"]
            }
            require(
                len(rows) == 50
                and rows.keys() == predicted.keys()
                and all(
                    predicted[k]["target_key"] == e.get("combo_id", e.get("atom_id"))
                    and predicted[k]["manifest_sha256"] == key["manifest_sha256"]
                    for k, e in rows.items()
                ),
                "bank target mismatch",
            )
            yield from rows.values()


def norm(text):
    return " ".join(str(text or "").casefold().split())


class Closure:
    """Union on typed evidence only. A shared pair does not alias its members."""

    def __init__(self):
        self.parent = {}

    def find(self, k):
        p = self.parent
        p.setdefault(k, k)
        while p[k] != k:
            p[k] = p[p[k]]
            k = p[k]
        return k

    def join(self, keys):
        roots = set()
        for key in keys:
            if not key[1]:
                continue
            if key[0] == "entity":
                # Match split_guard across all vintages, including per-member
                # card keys. Alias overlap quarantines, never validates a match.
                aliases = subject_keys(key[1]) - {"unknown"}
                if not aliases:
                    continue
                roots.update(self.find(("deny_alias", a)) for a in aliases)
            roots.add(self.find(key))
        if roots:
            root = min(roots)
            for k in roots:
                self.parent[k] = root

    def add(self, t):
        keys = [("atom", t.get("atom_id"))]
        for key, kind in (
            ("story_cluster_id", "story"),
            ("alias_subject_id", "entity"),
            ("entity_key", "entity"),
            ("normalized_subject_key", "entity"),
            ("primary_entity", "entity"),
            ("secondary_entity", "entity"),
            ("sem__primary_entity", "entity"),
            ("sem__secondary_entity", "entity"),
            ("entity_key_struct", "entity"),
            ("twin_equivalence_id", "twin"),
            ("parent_group_id", "parent"),
            ("entailment_group_id", "entailment"),
        ):
            keys.append((kind, norm(t.get(key))))
        for source, external in contract_keys(
            norm(t.get("source") or t.get("venue")), t.get("external_id")
        ):
            keys.append(("external", f"{source}:{external}"))
        for col in ("raw_title", "title", "normalized_title_key"):
            keys.append(("text", norm(t.get(col))))
        self.join(keys)

    def entry(self, e):
        if "atom_ids" not in e:
            self.add(e)
            return
        for i, key in enumerate(members(e)):
            links = [("atom", key)]
            for col, kind in (
                ("story_cluster_ids", "story"),
                ("entity_keys", "entity"),
            ):
                if e.get(col):
                    require(len(e[col]) == len(members(e)), "member count changed")
                    links.append((kind, norm(e[col][i])))
            self.join(links)


def arena_rows(rows):
    index(rows, "slate_id")
    require(len({r["grader_id"] for r in rows}) == 1, "unlinked duels")
    for r in rows:
        _, verified = read_turn(r)
        yield {**r["shown"], "graded_at": verified["graded_at"]}


def _choice(r):
    shown = parse(r.get("shown_text_json") or "{}")
    require(isinstance(shown, dict), "missing comparison layout")
    mode = shown.get("grade_encoding")
    if str(r.get("population_regime", "")).startswith("comparisons_861_"):
        require(mode in (None, "raw_db"), "conflicting encoding")
        mode = "raw_db"
    raw = r.get("raw_grade")
    require(
        isinstance(raw, str) and mode in ("canonical", "raw_db"),
        "missing comparison encoding",
    )
    expected = raw if mode == "canonical" else _FUN_CHOICE_RAW_TO_CANON.get(raw)
    require(
        expected in _FUN_CHOICE_RAW_TO_CANON.values()
        and expected == r.get("canonical_grade"),
        "preference decoding",
    )


class Exclusions(set):
    """Carry structural bindings independently of any accepted or scorable vote.

    Replay against each later catalog, even if the other side never resolves.
    Only the exclusion set is extended. No labels or ordering are inferred.
    """

    def __init__(self, choices=()):
        super().__init__()
        self.choices = set(choices)
        self.resolved = set()

    def __eq__(self, other):
        """Compare current atom membership. Bindings govern later catalog replays."""
        return super().__eq__(other)

    def resolve(self, atoms):
        if not self.choices:
            return set()
        for a in atoms:
            if a.get("atom_kind") not in ("binary_market", "field_market", "field_outcome_leg"):
                continue
            for raw in comparison_keys(a.get("source") or a.get("venue"), a.get("external_id")):
                key = choice_identity(raw)
                if key in self.choices:
                    self.add(a["atom_id"])
                    self.resolved.add(key)
        return self.choices - self.resolved


def _shown_bindings(row):
    shown = parse(row.get("shown_text_json") or "{}")
    require(isinstance(shown, dict), "bad comparison structure")
    for field_name in ("left_keys", "right_keys"):
        side = shown.get(field_name, [])
        require(
            isinstance(side, list)
            and all(isinstance(key, str) and key.startswith("fun:") for key in side),
            "invalid choice history",
        )
        yield {choice_identity(alias) for key in side for alias in shown_keys(key)}


def warehouse(rows, *, atoms=(), comparison_keys=None, comparison_exposure=None):
    index(rows, "judgment_uid")
    counts = Counter()
    exposed = Exclusions()
    reserved = Exclusions()
    for r in comparison_keys or ():
        key = r["identity"]
        require(
            isinstance(key, str) and key.startswith("fun:") and len(key) == 68,
            "invalid choice binding",
        )
        exposed.choices.add(key)
    for r in comparison_exposure or ():
        require(
            isinstance(r["atom_id"], str) and r["atom_id"].strip(),
            "invalid structural exposure",
        )
        exposed.add(r["atom_id"])
    partial = unkeyed = 0
    for r in rows:
        ids = set()
        side_sizes = []
        for field_name in ("atom_ids_json", "right_atom_ids_json"):
            side = parse(r.get(field_name) or "[]")
            require(
                isinstance(side, list)
                and all(isinstance(x, str) and x.strip() for x in side),
                "invalid member list",
            )
            side_sizes.append(len(side))
            ids.update(side)
        if r.get("surface") == "label_fun_choice":
            left, right = _shown_bindings(r)
            exposed.choices.update(left, right)
            if r["is_sealed_eval"]:
                reserved.choices.update(left, right)
            partial += int(not all(side_sizes))
            unkeyed += int(not left or not right)
        exposed.update(ids)
        if r["is_sealed_eval"]:
            reserved.update(ids)
            counts["sealed"] += 1
        elif (
            r["judgment_type"] == "claim_truth_excluded"
            or r["surface"] == "label_claim"
        ):
            counts["claims"] += 1
        elif r["judgment_type"] in ("pairwise_pref", "group_vs_single"):
            if r["surface"] == "label_fun_choice":
                _choice(r)
            counts["preferences"] += 1
        elif r["judgment_type"] == "ordinal_5":
            counts["ordinal"] += 1
        else:
            counts["unclassified"] += 1
    catalog = list(atoms.values() if isinstance(atoms, dict) else atoms)
    unresolved = exposed.resolve(catalog)
    reserved.resolve(catalog)
    return (
        {
            "rows": len(rows),
            "comparison_history": {
                "both_structural_tables": comparison_keys is not None
                and comparison_exposure is not None,
                "missing_resolved_side": partial,
                "missing_key_side": unkeyed,
                "unresolved_bindings": len(unresolved),
                "complete": comparison_keys is not None
                and comparison_exposure is not None
                and not unresolved
                and not unkeyed
                and not partial
                and not exposed.difference(x["atom_id"] for x in catalog),
            },
            "partitions": len({r["grader_id"] for r in rows}),
            **counts,
        },
        exposed,
        reserved,
    )


class Archive:
    """Private normalized records. Owner linkage is explicit, never inferred from counts."""

    def __init__(self, files, *, same_audience=False):
        self.linked = same_audience is True
        self.cards = list(cards(files))
        self.bank = list(local_bank(files))
        self.arena = list(
            arena_rows(files("arena/taste_arena_live_export_20261221.json")["rows"])
        )
        self.atoms = index(files("tables/referenced_and_active_atoms.jsonl"), "atom_id")

        def optional(name):
            path = f"tables/warehouse__{name}.jsonl"
            return files(path) if path in files.hashes else None

        self.warehouse, self.extra, reserved = warehouse(
            files("tables/warehouse__unified_judgments.jsonl"),
            atoms=self.atoms,
            comparison_keys=optional("comparison_keys"),
            comparison_exposure=optional("comparison_exposure"),
        )
        self.legacy = len(files("tables/warehouse__prospective_predictions.jsonl"))
        self.meta = self.atoms.copy()
        self.groups = g = Closure()
        for a in self.atoms.values():
            g.add(a)
            if a["is_sealed_eval"]:
                reserved.add(a["atom_id"])

        def add_catalog(rows):
            # Metadata keeps its original scoring vintage. Exclusions must see
            # every intact identity, including later revisions of the same ID.
            self.extra.resolve(rows)
            reserved.resolve(rows)
            for a in rows:
                g.add(a)
                if a.get("is_sealed_eval"):
                    reserved.add(a["atom_id"])

        add_catalog(files("tables/unlocks_v3__atom_enrichment_v3.jsonl"))
        for stem in (
            "w6_fresh_public_markets",
            "w7_fresh_public_markets",
            "w9_screened_universe",
        ):
            doc = files(ROOT + stem + ".json")
            add_catalog(doc["markets"])
            for a in doc["markets"]:
                self.meta.setdefault(a["atom_id"], a)
        require(
            _utc(doc["created_at_utc"])
            < min(_utc(c.forecast["frozen_at"]) for c in self.cards if c.wave == "w9"),
            "late screen",
        )
        self.screen = index(doc["markets"], "atom_id")
        for v in (4, 5):
            add_catalog(files(BANK + f"w10_v{v}_equivalence_manifest.json")["members"])
        for e in [c.entry for c in self.cards] + self.bank:
            g.entry(e)
        for t in self.arena:
            for side in "ab":
                g.join(
                    [
                        ("text", norm(t["card_" + side + "_title"])),
                        ("arena", str(t["card_" + side + "_id"])),
                    ]
                )
        self.reserved = self.roots(reserved)
        self.prior = {}
        exposed = set()
        for w in ("w1", "w2", *WAVES):
            self.prior[w] = frozenset(exposed)
            for c in self.cards:
                if c.wave == w:
                    exposed.update(self.roots(c.ids))
        self.seen = set(self.roots(self.extra)) | {
            g.find(("arena", str(t[f"card_{s}_id"]))) for t in self.arena for s in "ab"
        }
        for e in [c.entry for c in self.cards] + self.bank:
            self.seen.update(self.roots(members(e)))

    def roots(self, ids):
        return frozenset(self.groups.find(("atom", k)) for k in ids)

    def development(self, c):
        roots = self.roots(c.ids)
        return (
            c.answer is not None
            and len(roots) == len(c.ids)
            and not self.reserved.intersection(roots)
        )

    def novel(self, c):
        return self.development(c) and self.roots(c.ids).isdisjoint(self.prior[c.wave])

    def components(self, c):
        if c.wave == "w9":
            return tuple(self.screen.get(k, {}).get("e1_v9") for k in c.ids)
        return tuple(c.entry.get("member_e1_v" + c.wave[1:], ()))

    def aggregate(self):
        grouped = defaultdict(list)
        for c in self.cards:
            grouped[c.wave, c.kind].append(c)
        bywave = {}
        for (w, kind), rows in grouped.items():
            used = [c for c in rows if self.development(c)]
            rec = {
                "records": len(rows),
                "answers": sum(r.answer is not None for r in rows),
                "pre_import": sum(bool(r.forecast) for r in rows),
                "receipt_bound_key": sum(r.key_bound for r in rows),
                "invalid_probability": sum(
                    not 0 <= r.forecast.get("p_great", 0) <= 1 for r in rows
                ),
                "development": len(used),
                "novel": sum(self.novel(c) for c in used),
                "grades": counts(used),
            }
            if kind == "combos":
                rec.update(
                    {
                        "model": counts([r for r in used if not r.control]),
                        "controls": counts([r for r in used if r.control]),
                        "pairs": counts([r for r in used if len(r.ids) == 2]),
                        "larger": counts([r for r in used if len(r.ids) > 2]),
                        "profile": profile(self, used),
                    }
                )
            bywave.setdefault(w, {})[kind] = rec
        parts = {
            c.ids[0]: c.answer
            for c in self.cards
            if c.kind == "synergy" and self.development(c)
        }
        complete = [
            c
            for c in self.cards
            if c.kind == "combos"
            and c.wave == "w2"
            and self.development(c)
            and set(c.ids) <= parts.keys()
        ]
        return {
            "waves": bywave,
            "atoms": len(self.atoms),
            "warehouse_unlinked": self.warehouse,
            "legacy_forecasts_unverified": self.legacy,
            "first_save_verified": 0,
            "bank_shadow_rows": len(self.bank),
            "arena": {
                "turns": len(self.arena),
                "checks": sum(t["is_check"] for t in self.arena),
                "revisions": sum(t["revised"] for t in self.arena),
                "flagged": sum(bool(t["issue_tags"]) for t in self.arena),
            },
            "component_complete": len(complete),
            "independently_non_great": counts(
                [
                    c
                    for c in complete
                    if self.linked and all(parts[k] != "great" for k in c.ids)
                ]
            )
            if self.linked
            else None,
        }


def counts(rows):
    return {g: sum(r.answer == g for r in rows) for g in GRADES}


def profile(archive, rows):
    """Only descriptive contemporaneous fields or explicitly marked snapshot joins."""
    spreads = []
    volumes = []
    domains = Counter()
    maxima = []
    fresh = []
    for c in rows:
        p = sorted(c.entry["probabilities"])
        spreads.append(100 * (p[-1] - p[-2]))
        info = [archive.meta.get(k, {}) for k in c.ids]
        if all(a.get("volume_24h") is not None for a in info):
            volumes.append(min(a["volume_24h"] for a in info))
        for a in info:
            domains[norm(a.get("sem__macro_domain") or a.get("macro_domain"))] += 1
        s = archive.components(c)
        if len(s) == len(c.ids) and None not in s:
            maxima.append(max(s))
        if c.entry.get("is_fresh_post_dec19") is not None:
            fresh.append(c)

    def stats(v):
        if not v:
            return None
        m = sum(v) / len(v)
        sd = math.sqrt(sum((x - m) ** 2 for x in v) / len(v))
        return {
            "n": len(v),
            "median": median(v),
            "skew": sum(((x - m) / sd) ** 3 for x in v) / len(v) if sd else None,
        }

    unknown = domains.pop("", 0)
    return {
        "top_two_gap_points": stats(spreads),
        "competitive": sum(8 - 1e-8 <= x <= 30 + 1e-8 for x in spreads),
        "snapshot_min_volume_24h": stats(volumes),
        "open_interest": None,
        "stronger_component": stats(maxima),
        "macro_domains": len(domains),
        "mix": {
            d: domains[d]
            for d in (
                "politics_law",
                "sports",
                "tech_ai",
                "economy_weather",
                "entertainment_celebrity",
                "science_weird_religion",
            )
        },
        "largest_domain_members": max(domains.values(), default=0),
        "unmapped_domain": unknown,
        "fresh": counts([c for c in fresh if c.entry["is_fresh_post_dec19"]]),
        "older": counts([c for c in fresh if not c.entry["is_fresh_post_dec19"]]),
    }
