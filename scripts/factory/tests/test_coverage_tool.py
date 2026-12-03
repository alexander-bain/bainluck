from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_coverage import executable_lines


class CoverageToolTests(unittest.TestCase):
    def test_reads_the_line_number_in_both_instruction_formats(self):
        code = compile("value = 1", "<coverage-test>", "exec")
        instructions = (
            SimpleNamespace(opname="LOAD_CONST", starts_line=37),
            SimpleNamespace(opname="LOAD_CONST", starts_line=True, line_number=37),
        )
        for instruction in instructions:
            with self.subTest(instruction=instruction), patch(
                "check_coverage.dis.get_instructions", return_value=[instruction]
            ):
                self.assertEqual(executable_lines(code), {37})

    def test_skips_synthetic_instructions_without_a_source_line(self):
        code = compile("value = 1", "<coverage-test>", "exec")
        instruction = SimpleNamespace(opname="PUSH_EXC_INFO", starts_line=True, line_number=None)
        with patch("check_coverage.dis.get_instructions", return_value=[instruction]):
            self.assertEqual(executable_lines(code), set())
