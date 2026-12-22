"""Offline admission for new research waves. No inbox access or outcome inputs."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from decimal import Decimal

from .topic_priors import flags

# Positive categories from the reviewed semantic screen. Future or unclassified
# categories abstain. Do not infer an asset or jurisdiction from a title.
SCOPES = {
    "asset": {"none", "broad_index", "macro", "non_strike_business"},
    "sport": {"none", "major_event", "major_season"},
    "politics": {"none", "us_national"},
    "weather": {"none", "other_weather"},
}
BRIDGES = {
    "G1_parallel_family",
    "G1b_cross_format",
    "G1b_multi_honor",
    "G2_persona_crossroads",
    "G3_civic_collision",
    "G4_numeric_rhyme",
}
CONTROL = "matched_random_control"
GREAT_FLOOR = 0.35


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def has_trading_volume(atom):
    volume = atom.get("volume_24h")
    return _number(volume) and volume > 0


def selection_input(evidence):
    """Selection provenance stays outside model features and blinded displays."""
    if type(evidence.get("through_wave")) is not int or evidence["through_wave"] < 8:
        raise ValueError("selection requires complete history through Wave 8")
    screen = evidence.get("screen")
    if not isinstance(screen, dict) or not screen:
        raise ValueError("missing semantic screen")
    return screen


def check_features(names):
    # The internal single model uses an explicit feature vector. Require the
    # external whole-question probability head to disclose its inputs as well.
    if (
        not isinstance(names, list)
        or not names
        or any(
            not isinstance(n, str) or not n.strip() or "is_fresh" in n.casefold()
            for n in names
        )
    ):
        raise ValueError("missing feature list or forbidden freshness input")


def cluster_key(row):
    if isinstance(row, dict) and isinstance(row.get("entity_cluster"), str):
        cluster = " ".join(row["entity_cluster"].casefold().split())
        if cluster not in {"", "unknown", "none", "other"}:
            return cluster
    return None


def screen_member(atom, screen):
    row = screen.get(atom["atom_id"])
    if not isinstance(row, dict) or any(
        row.get(key) not in allowed for key, allowed in SCOPES.items()
    ):
        return None
    cluster = cluster_key(row)
    salience = row.get("salience_0_4")
    if (
        not cluster
        or not has_trading_volume(atom)
        or not _number(salience)
        or not 3 <= salience <= 4
    ):
        return None
    priors = flags(atom)
    if atom.get("is_crypto") or any(
        priors[k] for k in ("esports", "foreign_politics", "state_city_politics")
    ):
        return None
    # A source veto wins over a contradictory annotation. Structural scope
    # tags catch long-tail assets, props and races with generic source labels.
    tags = {
        str(atom.get(k) or "").strip().casefold().replace(" ", "_").replace("-", "_")
        for k in (
            "category",
            "llm_sport_category",
            "primary_entity_type",
            "life_domain",
            "macro_domain",
            "predicate_family",
            "asset_class",
            "office_level",
        )
    }
    if tags & {
        "crypto",
        "crypto_price",
        "cryptocurrency",
        "token",
        "fdv",
        "crypto_token",
        "stock_price",
        "equity_price",
        "single_stock_strike",
        "commodity_price",
        "commodity_strike",
        "micro_game",
        "obscure_sports",
        "district",
        "regional",
        "district_politics",
        "regional_politics",
        "daily_city_temperature",
    }:
        return None
    if priors["commodity_crypto_stock"] and row["asset"] == "none":
        return None
    if ("sports" in tags or priors["soccer"]) and row["sport"] == "none":
        return None
    if (
        tags & {"politics", "elections", "us_politics", "election_win"}
        and row["politics"] != "us_national"
    ):
        return None
    if "weather" in tags and row["weather"] == "none":
        return None
    return cluster


def competitive(a, b):
    values = [m.get("p_market") for m in (a, b)]
    return all(_number(p) and 0 <= p <= 1 for p in values) and (
        Decimal(".08")
        <= abs(Decimal(str(values[0])) - Decimal(str(values[1])))
        <= Decimal(".30")
    )


def _lineup_relation(generator, group):
    if generator == "G1_parallel_family" and len({m["atom_kind"] for m in group}) > 1:
        return "G1b_cross_format"
    return generator


def bridge_window(generator, bucket, propose):
    """Join by a shared semantic key, then by price over its entire sorted bucket.

    Bound output per anchor after structural checks. Tied, unrelated and
    ineligible neighbors cannot consume a slot. Never pair adjacent rank chunks.
    """
    if generator not in BRIDGES:
        return
    prices = [Decimal(str(a["p_market"])) for a in bucket]
    for a, price in zip(bucket, prices, strict=True):
        kept = 0
        lo = bisect_left(prices, price + Decimal(".08"))
        hi = bisect_right(prices, price + Decimal(".30"))
        for j in range(lo, hi):
            group = [a, bucket[j]]
            if propose(_lineup_relation(generator, group), group):
                kept += 1
                if kept >= 8:
                    break


def check_slate(cards, batch, previous=()):
    """Stop before a full proposal is committed, and again at review and offer."""
    occupied = set()
    for c in previous:
        occupied.update(c["fresh_v1"]["selection"]["clusters"])
    qualified = False
    for c in cards:
        evidence = c["fresh_v1"]["selection"]
        clusters = evidence["clusters"]
        if (
            len(clusters) != batch
            or len(c["atom_ids"]) != batch
            or not all(isinstance(v, str) and v for v in clusters)
            or occupied.intersection(clusters)
        ):
            raise ValueError("missing or repeated entity cluster")
        occupied.update(clusters)
        arm = c["acquisition_arm"]
        if batch == 2:
            generator = c["generator"]
            if (
                generator not in BRIDGES | {CONTROL}
                or not competitive(*evidence["legs"])
                or (
                    len(set(clusters)) == 1
                    and generator not in {"G1b_multi_honor", "G2_persona_crossroads"}
                )
            ):
                raise ValueError("invalid bridge or odds spread")
            check_features(evidence["features"])
            p = evidence["p_great"]
        else:
            p = c["predictions"]["E1_SingleStack"]["p_great"]
        if not _number(p) or not 0 <= p <= 1:
            raise ValueError("missing or invalid Great forecast")
        if (
            arm not in {CONTROL, "random_control", "discover_incumbent"}
            and p >= GREAT_FLOOR
        ):
            qualified = True
    if not qualified:
        raise ValueError("no model selection cleared the Great forecast floor")


def recheck_inventory(conn, cards):
    """Reapply the frozen semantic screen to the current warehouse before offer."""
    for card in cards:
        evidence = card["fresh_v1"]["selection"]
        for i, (atom_id, screen, cluster) in enumerate(
            zip(card["atom_ids"], evidence["screen"], evidence["clusters"], strict=True)
        ):
            row = conn.execute(
                """SELECT m.atom_id, m.is_crypto, m.p_market, m.volume_24h,
                          m.category, m.llm_sport_category, s.primary_entity_type,
                          s.predicate_family, s.life_domain, s.macro_domain,
                          s.geo_state, s.geo_anchor
                   FROM market_atoms m LEFT JOIN atom_semantics s USING(atom_id)
                   WHERE m.atom_id=? AND m.snapshot_id=?""",
                (atom_id, card["fresh_v1"]["snapshot_id"]),
            ).fetchone()
            if not row or screen_member(dict(row), {atom_id: screen}) != cluster:
                raise ValueError("selection screen no longer satisfied")
            if (
                len(card["atom_ids"]) == 2
                and row["p_market"] != evidence["legs"][i]["p_market"]
            ):
                raise ValueError("changed pair odds")
