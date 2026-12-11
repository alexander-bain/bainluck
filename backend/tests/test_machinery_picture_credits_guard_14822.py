"""Guard tests for #14822 picture credits completeness across container catalogs and covers."""

from __future__ import annotations

import json
from pathlib import Path

from app.utils.container_presentation import normalize_container_asset_url

REPO_ROOT = Path(__file__).resolve().parents[2]
SUBJECT_ART_PATH = REPO_ROOT / "backend" / "data" / "groupings" / "machinery_subject_art.json"
VERIFIED_ART_PATH = REPO_ROOT / "backend" / "data" / "discover" / "verified_discover_art.json"
GROUPINGS_DIR = REPO_ROOT / "backend" / "data" / "groupings"


def _load_verified_by_url() -> dict[str, dict]:
    data = json.loads(VERIFIED_ART_PATH.read_text(encoding="utf-8"))
    by_url: dict[str, dict] = {}
    for entry in data.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        raw_url = str(entry.get("url") or "").strip()
        if not raw_url:
            continue
        by_url[raw_url] = entry
        normalized = normalize_container_asset_url(raw_url)
        if normalized:
            by_url.setdefault(normalized, entry)
    return by_url


def test_every_attributed_machinery_subject_picture_is_on_picture_credits() -> None:
    subject_doc = json.loads(SUBJECT_ART_PATH.read_text(encoding="utf-8"))
    by_url = _load_verified_by_url()

    attributed_items: list[dict] = []
    for item in subject_doc.get("subjects") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        has_credit_meta = any(
            str(item.get(k) or "").strip()
            for k in ("author", "license", "licence", "source_page", "credit")
        )
        if has_credit_meta or "wikimedia" in url.lower():
            attributed_items.append(item)

    assert len(attributed_items) >= 19
    for item in attributed_items:
        key = item.get("key")
        url = str(item.get("url") or "").strip()
        author = str(item.get("author") or "").strip()
        license_val = str(item.get("license") or item.get("licence") or "").strip()
        source_page = str(item.get("source_page") or "").strip()

        assert url, f"{key} must have url"
        assert author, f"{key} must have author"
        assert license_val, f"{key} must have license"
        assert source_page, f"{key} must have source_page"

        credit_row = by_url.get(url) or by_url.get(normalize_container_asset_url(url) or "")
        assert credit_row is not None, f"{key} ({url}) missing from verified_discover_art.json"
        assert str(credit_row.get("author") or "").strip() == author, f"{key} author mismatch"
        assert str(credit_row.get("license") or "").strip() == license_val, f"{key} license mismatch"
        assert str(credit_row.get("source_page") or "").strip() == source_page, (
            f"{key} source_page mismatch"
        )


def test_every_candidate_cover_image_has_full_credit_and_credits_list_entry() -> None:
    by_url = _load_verified_by_url()
    cover_paths = sorted(GROUPINGS_DIR.rglob("*.json"))
    found_covers = 0

    for path in cover_paths:
        if path.name in {"machinery_subject_art.json", "paired_metric_register.json"}:
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        rule = doc.get("rule") if isinstance(doc, dict) else None
        if not isinstance(rule, dict):
            continue
        raw_url = str(rule.get("card_image_url") or "").strip()
        if not raw_url:
            continue
        found_covers += 1

        credit = str(rule.get("card_image_credit") or "").strip()
        author = str(rule.get("card_image_author") or "").strip()
        license_val = str(rule.get("card_image_license") or "").strip()
        source_page = str(rule.get("card_image_source_page") or "").strip()
        assert credit, f"{path.name} missing card_image_credit"
        assert author, f"{path.name} missing card_image_author"
        assert license_val, f"{path.name} missing card_image_license"
        assert source_page, f"{path.name} missing card_image_source_page"

        credit_row = by_url.get(raw_url) or by_url.get(normalize_container_asset_url(raw_url) or "")
        assert credit_row is not None, f"{path.name} cover {raw_url} missing from verified_discover_art.json"
        assert str(credit_row.get("author") or "").strip(), f"{path.name} cover author blank in credits list"
        assert str(credit_row.get("license") or "").strip(), f"{path.name} cover license blank in credits list"
        assert str(credit_row.get("source_page") or "").strip(), (
            f"{path.name} cover source_page blank in credits list"
        )

    assert found_covers >= 37


def test_five_scoped_attribution_records_match_source_pages_and_both_registers() -> None:
    backend_text = VERIFIED_ART_PATH.read_text(encoding="utf-8")
    frontend_path = REPO_ROOT / "frontend" / "lib" / "discover" / "verifiedDiscoverArt.json"
    assert frontend_path.read_text(encoding="utf-8") == backend_text

    doc = json.loads(backend_text)
    by_key = {
        entry["entity_key"]: entry
        for entry in (doc.get("entries") or [])
        if isinstance(entry, dict) and entry.get("entity_key")
    }

    expected_licenses = {
        "gavin-newsom": "Public domain in the United States; CC BY-SA 4.0",
        "ron-desantis": "Public domain in the United States",
        "jerome-powell": "Public domain in the United States",
        "andy-beshear": "Public Domain Mark (author-applied)",
        "public-white-christmas-map": (
            "Natural Earth outline data: public domain; finished map: Bain Luck"
        ),
    }
    for key, expected_license in expected_licenses.items():
        row = by_key[key]
        assert row["license"] == expected_license, f"{key}: {row['license']!r}"

    wc_map = by_key["public-white-christmas-map"]
    assert wc_map["license"].lower() != "public domain"
    assert "natural earth" in wc_map["license"].lower()
    assert "finished map: bain luck" in wc_map["license"].lower()

    wc_candidate = json.loads(
        (GROUPINGS_DIR / "candidates" / "machinery-white-christmas.json").read_text(encoding="utf-8")
    )
    assert wc_candidate["rule"]["card_image_license"] == expected_licenses["public-white-christmas-map"]
    assert wc_candidate["rule"]["card_image_credit"] == wc_map["credit"]
