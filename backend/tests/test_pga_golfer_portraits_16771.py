"""#16771 — Verified PGA Tour golfer portrait coverage & safety guards (100% offline)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

import pytest

from app.utils.discover_image_policy import (
    _fold_ascii,
    is_pexels_url,
    resolve_discover_market_image,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BE_REGISTER = REPO_ROOT / "backend" / "data" / "discover" / "verified_discover_art.json"
FE_REGISTER = REPO_ROOT / "frontend" / "lib" / "discover" / "verifiedDiscoverArt.json"

_ESPN_GOLF_URL_RE = re.compile(
    r"^https://a\.espncdn\.com/i/headshots/golf/players/full/([1-9][0-9]*)\.png$"
)
_ESPN_GOLF_PAGE_RE = re.compile(
    r"^https://www\.espn\.com/golf/player/_/id/([1-9][0-9]*)$"
)


def _load_register() -> dict:
    return json.loads(BE_REGISTER.read_text(encoding="utf-8"))


def _is_golf_entry(entry: dict) -> bool:
    return (
        entry.get("kind") == "person"
        and entry.get("presentation") == "portrait"
        and (
            entry.get("player_sport") == "golf"
            or "golf" in str(entry.get("verified_subject") or "").lower()
            or "/headshots/golf/" in str(entry.get("url") or "").lower()
        )
    )


def _is_pga_entry(entry: dict) -> bool:
    if not _is_golf_entry(entry):
        return False
    subject = str(entry.get("verified_subject") or "").lower()
    if "lpga" in subject:
        return False
    return True


def test_registers_are_byte_identical():
    assert BE_REGISTER.read_text(encoding="utf-8") == FE_REGISTER.read_text(
        encoding="utf-8"
    )


def test_at_least_150_distinct_verified_pga_portraits_with_clean_metadata():
    doc = _load_register()
    allowed_hosts = set(doc["allowed_hosts"])
    entries = doc["entries"]

    pga_entries = [e for e in entries if _is_pga_entry(e)]
    assert len(pga_entries) >= 150, f"Expected >=150 PGA portraits, got {len(pga_entries)}"

    seen_keys: set[str] = set()
    seen_urls: set[str] = set()
    for entry in entries:
        key = str(entry.get("entity_key") or "")
        url = str(entry.get("url") or "")
        assert key and key not in seen_keys, f"Duplicate or empty entity_key: {key}"
        seen_keys.add(key)
        assert not is_pexels_url(url), f"Stock photo URL found for {key}: {url}"
        if _is_golf_entry(entry):
            assert url and url not in seen_urls, f"Duplicate golf portrait URL: {url}"
            seen_urls.add(url)
            parsed = urlparse(url)
            assert parsed.scheme == "https", f"Non-HTTPS URL for {key}: {url}"
            assert parsed.hostname in allowed_hosts, f"Unlisted host for {key}: {url}"
            assert entry.get("kind") == "person"
            assert entry.get("presentation") == "portrait"

    espn_pga = [e for e in pga_entries if e.get("espn_golf_id") is not None]
    assert len(espn_pga) >= 150
    for entry in espn_pga:
        gid = entry["espn_golf_id"]
        assert isinstance(gid, int) and gid > 0
        assert entry.get("player_sport") == "golf"
        assert entry.get("credit") == "ESPN Golf"
        m_url = _ESPN_GOLF_URL_RE.fullmatch(entry["url"])
        assert m_url and int(m_url.group(1)) == gid, f"URL mismatch for {entry}"
        m_page = _ESPN_GOLF_PAGE_RE.fullmatch(entry["source_page"])
        assert m_page and int(m_page.group(1)) == gid, f"source_page mismatch for {entry}"


def test_no_alias_collisions_between_golf_and_non_golf_entries():
    doc = _load_register()
    golf_aliases: dict[str, str] = {}
    other_aliases: dict[str, str] = {}

    for entry in doc["entries"]:
        target = golf_aliases if _is_golf_entry(entry) else other_aliases
        for alias in entry.get("aliases") or []:
            fa = _fold_ascii(str(alias))
            if not fa:
                continue
            if _is_golf_entry(entry):
                assert fa not in other_aliases, (
                    f"Golf alias {alias!r} ({entry['entity_key']}) collides with {other_aliases[fa]}"
                )
            else:
                assert fa not in golf_aliases, (
                    f"Non-golf alias {alias!r} ({entry['entity_key']}) collides with {golf_aliases[fa]}"
                )
            target.setdefault(fa, str(entry.get("entity_key")))


@pytest.mark.parametrize(
    "name,expected_host",
    [
        ("Scottie Scheffler", "wikimedia.org"),
        ("Rory McIlroy", "wikimedia.org"),
        ("Xander Schauffele", "a.espncdn.com"),
        ("Collin Morikawa", "a.espncdn.com"),
        ("Hideki Matsuyama", "a.espncdn.com"),
        ("Ludvig Åberg", "a.espncdn.com"),
        ("Ludvig Aberg", "a.espncdn.com"),
        ("Viktor Hovland", "a.espncdn.com"),
        ("Tommy Fleetwood", "a.espncdn.com"),
    ],
)
def test_marquee_pga_golfers_resolve_in_golf_and_do_not_leak_to_other_sports(
    name: str, expected_host: str
):
    golf_res = resolve_discover_market_image(
        name=f"{name} to win?",
        category="golf",
        top_outcomes=[{"name": name, "probability": 0.25}, {"name": "Other", "probability": 0.75}],
        image_url="https://images.pexels.com/photos/999999/pexels-photo-999999.jpeg?h=350",
    )
    assert golf_res["image_url"] is not None
    assert expected_host in golf_res["image_url"]
    assert golf_res["image_presentation"] == "portrait"
    assert not is_pexels_url(golf_res["image_url"])

    if expected_host == "a.espncdn.com":
        for wrong_cat in ("basketball", "politics"):
            other_res = resolve_discover_market_image(
                name=f"Will {name} win?",
                category=wrong_cat,
                top_outcomes=[{"name": name, "probability": 0.25}],
                image_url="https://images.pexels.com/photos/999999/pexels-photo-999999.jpeg?h=350",
            )
            assert other_res["image_url"] != golf_res["image_url"]
