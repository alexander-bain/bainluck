"""Soft model covariates, derived from source taxonomy and semantic slots only."""

from __future__ import annotations

NAMES = (
    "soccer",
    "esports",
    "foreign_politics",
    "state_city_politics",
    "commodity_crypto_stock",
)


def flags(item):
    get = item.get if isinstance(item, dict) else lambda k: getattr(item, k, None)

    def norm(k):
        return str(get(k) or "").casefold().strip().replace("-", "_").replace(" ", "_")

    slots = {
        norm(k)
        for k in (
            "category",
            "llm_sport_category",
            "macro_domain",
            "life_domain",
            "predicate_family",
            "primary_entity_type",
            "sport",
            "asset_class",
            "office_level",
        )
    }
    political = bool(
        slots
        & {
            "election",
            "elections",
            "election_win",
            "politics",
            "political",
            "politics_law",
            "us_politics",
            "government",
            "politician",
            "political_office",
            "political_party",
            "election_winner",
        }
    )
    geo = norm("geo_anchor").split(":")
    country = norm("country_code") or (
        geo[0] if len(geo) > 1 or len(geo[0]) == 2 else ""
    )
    domestic = country in {"us", "usa", "united_states"}
    foreign = (
        len(country) == 2 and country not in {"us", "xx", "na"}
    ) or country == "international"
    local = (
        (domestic and len(geo) > 1)
        or bool(get("geo_state"))
        or bool(
            slots
            & {"state", "municipal", "city", "local", "county", "governor", "mayor"}
        )
    )
    return dict(
        zip(
            NAMES,
            map(
                float,
                (
                    bool(
                        slots
                        & {
                            "soccer",
                            "association_football",
                            "fifa",
                            "uefa",
                            "mls",
                            "epl",
                            "premier_league",
                        }
                    ),
                    bool(
                        slots
                        & {
                            "esports",
                            "e_sports",
                            "esport",
                            "esports_match",
                            "competitive_gaming",
                        }
                    ),
                    bool(
                        slots
                        & {
                            "foreign_politics",
                            "international_politics",
                            "world_elections",
                        }
                    )
                    or political
                    and foreign,
                    bool(
                        slots
                        & {
                            "state_city_politics",
                            "state_politics",
                            "local_politics",
                            "mayoral_election",
                            "gubernatorial_election",
                        }
                    )
                    or political
                    and local
                    and not foreign,
                    bool(get("is_crypto"))
                    or bool(
                        slots
                        & {
                            "commodity_crypto_stock",
                            "stock",
                            "stocks",
                            "stock_price",
                            "equity_price",
                            "equities",
                            "crypto",
                            "crypto_price",
                            "cryptocurrency",
                            "commodity",
                            "commodity_price",
                            "commodities",
                        }
                    ),
                ),
            ),
            strict=True,
        )
    )


def features(members):
    rows = [flags(m) for m in members]
    return {"lp_" + key: max(r[key] for r in rows) for key in NAMES}
