"""Optional Discover art. An entity ID never falls back to a display-name search."""

import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from app.utils.discover_image_policy import _load_verified_register
from app.utils.film_poster_art import _is_tmdb_poster_url
from app.utils.sport_keys import (
    ESPN_SPORT_MAPPING,
    SPORT_LEAGUE_MAP,
    get_llm_category_for_prefix,
    league_identity,
    sport_family_key,
)

_SUBJECTS = Path(__file__).resolve().parents[2] / "data/groupings/machinery_subject_art.json"
_HOSTS = {
    "a.espncdn.com",
    "image.tmdb.org",
    "thumb.wikimedia.org",
    "upload.wikimedia.org",
    "static.tvmaze.com",
}
# Registry kinds and asset kinds use different vocabularies.
_KINDS = {
    "team": ("team_logo", "crest"),
    "person": ("person", "portrait"),
    "organisation": ("organization", "logo"),
    "creative_work": ("film", "poster"),
}


@lru_cache(maxsize=1)
def _subject_index():
    try:
        doc = json.loads(_SUBJECTS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    index = {}
    rows = doc.get("subjects") if isinstance(doc, dict) else None
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and isinstance(key := row.get("key"), str):
            index[key] = None if key in index else row
    return index


def _safe(url):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc in _HOSTS and parsed.path.startswith("/")
    except ValueError:
        return False


def _keys(entity):
    for key in (entity.get("slug"), entity.get("external_ref")):
        if isinstance(key, str) and key and key == key.strip():
            yield key


def ambiguous_art_keys(entities: dict) -> set[tuple[str, str]]:
    """Both identifier columns are indexed, but neither is unique across the batch."""
    owners = {}
    ambiguous = set()
    for eid, entity in entities.items():
        if not isinstance(entity, dict) or not isinstance(kind := entity.get("kind"), str):
            continue
        for key in _keys(entity):
            if owners.setdefault((kind, key), eid) != eid:
                ambiguous.add((kind, key))
    return ambiguous


def _matches_sport(entity, asset, url):
    key = entity.get("sport_key")
    if not key:
        return True
    if not isinstance(key, str):
        return False
    family = sport_family_key(key)
    sport = get_llm_category_for_prefix(family or "")
    if asset.get("player_sport") and asset["player_sport"] != sport:
        return False

    # Some older portraits have no player_sport. ESPN uses a league or sport
    # directory. Its name can veto an exact key, never supply one.
    parsed = urlsplit(url)
    parts = parsed.path.split("/")
    if parsed.hostname != "a.espncdn.com" or parts[1:3] not in (
        ["i", "headshots"],
        ["i", "teamlogos"],
    ):
        return True
    if len(parts) < 5 or not parts[3]:
        return False
    directory = parts[3]
    # Group-scoped boards can share an ESPN path while retaining distinct
    # league identities. Use the path only for this artwork check.
    league = league_identity(key) or key
    path = ESPN_SPORT_MAPPING.get(league, league)
    if "/" in path:
        return directory in path.split("/")
    # Only a bare sport can accept any league in its family.
    return directory == sport or (key == family and (sport, directory) in SPORT_LEAGUE_MAP.values())


def resolve_entity_art(
    entity_id: int, entities: dict, teams: dict, *, ambiguous=None
) -> dict | None:
    entity = entities.get(entity_id)
    if not entity or entity.get("id") != entity_id:
        return None
    kind = entity.get("kind")
    if not isinstance(kind, str) or kind not in _KINDS:
        return None
    expected, style = _KINDS[kind]
    team_id = entity.get("source_team_id")
    if kind == "team" and type(team_id) is int and team_id > 0:
        team = teams.get(team_id)
        if team and team.get("id") == team_id:
            for field in ("logo_url_large", "logo_url"):
                if _safe(url := team.get(field)):
                    return {"kind": style, "url": url}

    register = _load_verified_register()
    subjects = _subject_index()
    if ambiguous is None:
        ambiguous = ambiguous_art_keys(entities)
    choices = {}
    for key in _keys(entity):
        for index, lookup in ((register, "key:" + key), (subjects, key)):
            if lookup not in index:
                continue
            asset = index[lookup]
            if (kind, key) in ambiguous or not asset or asset.get("kind") != expected:
                return None
            url = asset.get("url")
            if not _safe(url) or (style == "poster" and not _is_tmdb_poster_url(url)):
                continue
            if not _matches_sport(entity, asset, url):
                return None
            choice = {"kind": style, "url": url}
            if isinstance(asset.get("credit"), str) and asset["credit"]:
                choice["credit"] = asset["credit"]
            choices.setdefault(url, choice)
    # Two identifiers pointing to different assets are ambiguous.
    return next(iter(choices.values())) if len(choices) == 1 else None
