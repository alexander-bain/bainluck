"""Guards for the frozen Round 2 entity-link screen."""

import gzip
import json
from pathlib import Path
import tempfile
import unittest

from screen_entity_links import _checked_archive, dry_run, screen_links


def market(market_id, name):
    return {"market_id": market_id, "name": name}


def link(market_id, wikidata_id, surface, status="sure"):
    return {
        "market_id": market_id,
        "wikidata_id": wikidata_id,
        "surfaces": [surface],
        "status": status,
        "why_not_sure": [],
    }


def whole_rule(surface, wikidata_id, count, evidence):
    return {
        "surface": surface,
        "wikidata_id": wikidata_id,
        "market_count": count,
        "evidence_market_ids": evidence,
    }


def group_rule(surface, wikidata_id, count, representative):
    return {
        "surface": surface,
        "wikidata_id": wikidata_id,
        "title_prefix": ["index", "500", "up", "or"],
        "market_count": count,
        "representative_market_id": representative,
    }


class ScreenLinksTests(unittest.TestCase):
    def test_whole_link_matches_both_exact_spelling_and_wikidata_id(self):
        markets = [market(n, "Sample market") for n in range(1, 5)]
        links = [
            link(1, "Q1", "Shared spelling"),
            link(1, "Q2", "Shared spelling"),
            link(2, "Q1", "Other spelling"),
            link(3, "Q1", "shared spelling"),
            link(4, "Q1", "Shared spelling", status="unsure"),
        ]
        rules = {
            "whole_links": [whole_rule("Shared spelling", "Q1", 1, [1])],
            "title_groups": [],
        }

        screened, receipt = screen_links(markets, links, rules)

        self.assertEqual(screened[0]["status"], "unsure")
        self.assertEqual(screened[0]["why_not_sure"], ["checker_whole_link"])
        self.assertEqual(screened[1:], links[1:])
        self.assertEqual(links[0]["status"], "sure")
        self.assertEqual(receipt["whole_link_screen"]["demoted_link_rows"], 1)
        self.assertEqual(receipt["combined"]["markets_losing_last_sure_link"], 0)
        self.assertEqual(receipt["sure_link_coverage"]["after"]["share_percent"], 75.0)

    def test_title_group_keeps_siblings_and_literal_index_numbers(self):
        markets = [
            market(1, "INDEX 500 — UP or Down this morning"),
            market(2, "Index 500, Up or Down this afternoon"),
            market(3, "Index 225 Up or Down this morning"),
            market(4, "Index 500 Up or Down this evening"),
        ]
        links = [
            link(1, "Q1", "Indexed alias"),
            link(2, "Q1", "Indexed alias"),
            link(3, "Q1", "Indexed alias"),
            link(4, "Q1", "Another alias"),
        ]
        rules = {
            "whole_links": [],
            "title_groups": [group_rule("Indexed alias", "Q1", 2, 2)],
        }

        screened, receipt = screen_links(markets, links, rules)

        self.assertEqual(
            [row["status"] for row in screened], ["unsure", "unsure", "sure", "sure"]
        )
        self.assertEqual(screened[0]["why_not_sure"], ["checker_title_group"])
        self.assertEqual(screened[2:], links[2:])
        self.assertEqual(receipt["title_group_screen"]["matched_markets"], 2)
        self.assertEqual(receipt["combined"]["markets_losing_last_sure_link"], 2)

    def test_overlap_counts_once_and_coverage_counts_unique_markets(self):
        markets = [
            market(1, "Index 500 Up or Down in May"),
            market(2, "Unrelated same spelling market"),
            market(3, "Index 500 Up or Down in July"),
            market(4, "An unaffected market"),
        ]
        links = [
            link(1, "Q1", "First"),
            link(2, "Q1", "First"),
            link(1, "Q2", "Second"),
            link(3, "Q2", "Second"),
            link(4, "Q3", "Third"),
        ]
        rules = {
            "whole_links": [whole_rule("First", "Q1", 2, [2])],
            "title_groups": [
                group_rule("First", "Q1", 1, 1),
                group_rule("Second", "Q2", 2, 3),
            ],
        }

        screened, receipt = screen_links(markets, links, rules)

        self.assertEqual(screened[0]["why_not_sure"], ["checker_whole_link"])
        self.assertEqual(
            receipt["whole_link_screen"]["markets_losing_last_sure_link"], 1
        )
        self.assertEqual(receipt["title_group_screen"]["matched_link_rows"], 3)
        self.assertEqual(receipt["title_group_screen"]["matched_markets"], 2)
        self.assertEqual(receipt["title_group_screen"]["already_demoted_link_rows"], 1)
        self.assertEqual(
            receipt["title_group_screen"]["additional_demoted_link_rows"], 2
        )
        self.assertEqual(
            receipt["combined"],
            {
                "demoted_link_rows": 4,
                "markets_with_demotions": 3,
                "markets_losing_last_sure_link": 3,
            },
        )
        coverage = receipt["sure_link_coverage"]
        self.assertEqual(coverage["before"]["markets_with_a_sure_link"], 4)
        self.assertEqual(coverage["after_whole_links"]["markets_with_a_sure_link"], 3)
        self.assertEqual(coverage["after"]["markets_with_a_sure_link"], 1)

    def test_same_count_with_a_different_middle_market_fails_the_guard(self):
        markets = [
            market(1, "Index 500 Up or Down in May"),
            market(2, "Index 500 Up or Down in June"),
        ]
        links = [link(n, "Q1", "Indexed alias") for n in (1, 2)]
        rules = {
            "whole_links": [],
            "title_groups": [group_rule("Indexed alias", "Q1", 2, 1)],
        }

        with self.assertRaisesRegex(ValueError, "Title-group evidence"):
            screen_links(markets, links, rules)

    def test_a_changed_archive_fails_before_screening(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "links.jsonl.gz"
            path.write_bytes(gzip.compress(b"{}\n"))

            with self.assertRaisesRegex(ValueError, "reviewed archive hash"):
                _checked_archive(path, "0" * 64)

    def test_round_two_archives_reproduce_the_committed_receipt(self):
        root = Path(__file__).resolve().parents[1]
        path = root / "check/round_2/entity_link_screen_receipt.json"
        expected = json.loads(path.read_bytes())

        self.assertEqual(dry_run(root), expected)
