"""Offline checks for the issue block and its mapping to the Gantt board."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest
from unittest.mock import call, patch

from scripts import board_dates as board


EXPLICIT = "#123 | start=2026-12-04 | target=2026-12-09 | owner=Builder B | A row"
PRESERVED = "#456 | start=- | target=2026-12-08 | owner=Speed | Another row"


def issue_body(*rows: str) -> str:
    return "\r\n".join(
        [EXPLICIT, board.START, "```text", *rows, "```", board.END, PRESERVED]
    )


class ParseRowsTests(unittest.TestCase):
    def test_reads_only_the_marked_block(self):
        self.assertEqual(
            board.parse_rows(issue_body(EXPLICIT, "", PRESERVED + " | detail")),
            [
                board.Row(123, "2026-12-04", "2026-12-09"),
                board.Row(456, None, "2026-12-08"),
            ],
        )

    def test_unfenced_block(self):
        self.assertEqual(
            board.parse_rows(f"{board.START}\n{PRESERVED}\n{board.END}"),
            [board.Row(456, None, "2026-12-08")],
        )

    def test_rejects_missing_duplicate_or_reversed_markers(self):
        for body in (
            EXPLICIT,
            issue_body(EXPLICIT) + "\n" + board.END,
            f"{board.END}\n{EXPLICIT}\n{board.START}",
            issue_body(),
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                board.parse_rows(body)

    def test_rejects_one_bad_row_even_when_another_is_valid(self):
        for bad_row, reason in (
            (EXPLICIT.replace("2026-12-09", "2026-02-30"), "Invalid date for #123"),
            (EXPLICIT.replace("2026-12-04", "20261204"), "Malformed board-dates row"),
            (EXPLICIT.replace("Builder B", " "), "Malformed board-dates row"),
            (EXPLICIT.replace("2026-12-09", "-"), "Malformed board-dates row"),
        ):
            with (
                self.subTest(bad_row=bad_row),
                self.assertRaisesRegex(ValueError, reason),
            ):
                board.parse_rows(issue_body(PRESERVED, bad_row))

    def test_rejects_duplicates(self):
        with self.assertRaisesRegex(ValueError, "Duplicate issue #123"):
            board.parse_rows(issue_body(EXPLICIT, EXPLICIT))


class ApplyRowsTests(unittest.TestCase):
    def setUp(self):
        self.url = "https://github.com/alexander-bain/bainluck/issues/456"
        self.row = board.Row(456, None, "2026-12-08")
        self.before = board.Card(self.url, "item", "2026-11-30", "2026-12-05")
        self.after = board.Card(self.url, "item", "2026-11-30", "2026-12-08")
        self.changed = []
        fields = patch.object(
            board,
            "project_fields",
            return_value=("project", {"Start": "s", "Target": "t"}),
        )
        self.read_card = patch.object(board, "read_card")
        self.gh = patch.object(board, "gh")
        self.addCleanup(fields.stop)
        self.addCleanup(self.read_card.stop)
        self.addCleanup(self.gh.stop)
        fields.start()
        self.read = self.read_card.start()
        self.write = self.gh.start()

    def sync(self, apply=True):
        with redirect_stdout(StringIO()):
            board.sync_rows([self.row], "board token", apply, self.changed)

    def test_preserves_start_and_skips_dates_that_already_match(self):
        self.read.side_effect = [self.before, self.after, self.after, self.after]
        self.sync()
        self.sync()
        self.assertEqual(self.changed, [456])
        self.write.assert_called_once_with(
            "project",
            "item-edit",
            "--id",
            "item",
            "--project-id",
            "project",
            "--field-id",
            "t",
            "--date",
            "2026-12-08",
            token="board token",
        )

    def test_preview_does_not_edit(self):
        self.read.return_value = self.before
        self.sync(apply=False)
        self.write.assert_not_called()
        self.assertEqual(self.changed, [])

    def test_adds_a_missing_listed_issue_then_sets_both_dates(self):
        self.row = board.Row(456, "2026-11-30", "2026-12-08")
        self.read.side_effect = [board.Card(self.url), self.after]
        self.write.side_effect = ['{"id": "item"}', "", ""]
        self.sync()
        self.assertEqual(self.changed, [456])
        self.assertEqual(
            self.write.call_args_list,
            [
                call(
                    "project",
                    "item-add",
                    "2",
                    "--owner",
                    board.OWNER,
                    "--url",
                    self.url,
                    "--format",
                    "json",
                    token="board token",
                ),
                call(
                    "project",
                    "item-edit",
                    "--id",
                    "item",
                    "--project-id",
                    "project",
                    "--field-id",
                    "s",
                    "--date",
                    "2026-11-30",
                    token="board token",
                ),
                call(
                    "project",
                    "item-edit",
                    "--id",
                    "item",
                    "--project-id",
                    "project",
                    "--field-id",
                    "t",
                    "--date",
                    "2026-12-08",
                    token="board token",
                ),
            ],
        )

    def test_failed_readback_names_issue_and_does_not_count_it(self):
        self.read.return_value = self.before
        with self.assertRaisesRegex(RuntimeError, "#456 readback mismatch"):
            self.sync()
        self.assertEqual(self.changed, [])


class WorkflowReceiptTests(unittest.TestCase):
    def test_missing_token_fails_and_posts_one_issue_receipt(self):
        with (
            patch.dict(board.os.environ, {}, clear=True),
            patch.object(
                board.sys, "argv", ["board_dates.py", "--apply", "--post-summary"]
            ),
            patch.object(board, "gh") as gh,
            redirect_stderr(StringIO()) as stderr,
        ):
            self.assertEqual(board.main(), 1)
        self.assertIn("Missing repository secret BOARD_DATES_TOKEN", stderr.getvalue())
        self.assertEqual(gh.call_count, 1)
        self.assertIn("/issues/14743/comments", gh.call_args.args[1])
        self.assertIn("0 changed rows verified", gh.call_args.kwargs["stdin"])
