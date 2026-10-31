"""The operator's voucher generator must stay in sync with the player.

The generator is a separate tool (tools/code_generator_gui.py) that shares
megaoke.core.credits for the key, alphabet and tiers. If either side drifts,
every printed voucher becomes worthless - so the code format and the PDF sheet
are tested here.
"""
import importlib.util
import os
import tempfile
import unittest

from megaoke.core import credits

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_generator():
    path = os.path.join(ROOT, "tools", "code_generator_gui.py")
    spec = importlib.util.spec_from_file_location("code_generator_gui", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestVoucherGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gen = load_generator()

    def test_generator_uses_the_players_tiers(self):
        self.assertEqual(set(self.gen.TIER_ORDER), set(credits.TIERS))

    def test_generated_codes_validate_in_the_player(self):
        for tier in credits.TIERS:
            code = credits.format_code(tier, "7K2")
            ok, parsed_tier, songs, message = credits.validate_code(code)
            self.assertTrue(ok, message)
            self.assertEqual(parsed_tier, tier)
            self.assertEqual(songs, credits.TIERS[tier]["songs"])

    def test_pdf_sheet_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "vouchers.pdf")
            page = [
                ("A", credits.format_code("A", "AAA")),
                ("B", credits.format_code("B", "BBB")),
            ]
            self.gen.build_voucher_pdf(path, [page])
            with open(path, "rb") as fh:
                data = fh.read()
        self.assertTrue(data.startswith(b"%PDF"), "not a PDF")
        self.assertIn(b"%%EOF", data[-64:], "truncated PDF")
        self.assertGreater(len(data), 500)

    def test_pdf_accepts_a_full_page(self):
        capacity = self.gen.COLS * self.gen.ROWS
        page = [("A", credits.format_code("A", f"{i:03d}")) for i in range(capacity)]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "full.pdf")
            self.gen.build_voucher_pdf(path, [page])
            self.assertTrue(os.path.getsize(path) > 500)

    def test_empty_sheet_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                self.gen.build_voucher_pdf(os.path.join(tmp, "empty.pdf"), [])


if __name__ == "__main__":
    unittest.main()
