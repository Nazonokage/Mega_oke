"""Pure helpers in parsers.py / utils.py: encoding selection, VLQ, clamping."""
import unittest

from megaoke.db import parsers
from megaoke.core import utils
from megaoke.db.parsers import clamp_u12, clamp_u16, get_encoding_for_language, normalize_sort_key, read_vlq
from megaoke.core.utils import LANGUAGE_TO_CHARSET, translate_text


class TestVlq(unittest.TestCase):
    def test_single_byte(self):
        self.assertEqual(read_vlq(bytes([0x7F]), 0), (0x7F, 1))

    def test_two_bytes(self):
        # 0x81 0x00 -> (0x01 << 7) | 0x00 = 128
        self.assertEqual(read_vlq(bytes([0x81, 0x00]), 0), (128, 2))

    def test_advances_past_prefix(self):
        data = bytes([0xFF, 0x81, 0x48])
        self.assertEqual(read_vlq(data, 1), (0xC8, 3))


class TestClamping(unittest.TestCase):
    def test_u16_bounds(self):
        self.assertEqual(clamp_u16(-5), 0)
        self.assertEqual(clamp_u16(70_000), 65_535)
        self.assertEqual(clamp_u16("42"), 42)
        self.assertEqual(clamp_u16(None), 0)

    def test_u12_bounds(self):
        self.assertEqual(clamp_u12(-1), 0)
        self.assertEqual(clamp_u12(9_999), 4_095)


class TestEncodingSelection(unittest.TestCase):
    def test_utf8_variants_win(self):
        for lang in ("KOREAN U", "CHINA U", "JAPAN U", "VIETNAM U", "TAIWAN U"):
            self.assertEqual(get_encoding_for_language(lang), "utf-8", lang)

    def test_legacy_codepages(self):
        self.assertEqual(get_encoding_for_language("JAPAN S"), "shift_jis")
        self.assertEqual(get_encoding_for_language("CHINA G"), "gbk")
        self.assertEqual(get_encoding_for_language("KOREA"), "euc-kr")
        self.assertEqual(get_encoding_for_language("THAI"), "cp874")

    def test_dialect_labels_use_gbk(self):
        self.assertEqual(get_encoding_for_language("GUANGDONG"), "gbk")
        self.assertEqual(get_encoding_for_language("MINNAN"), "gbk")

    def test_suffixed_labels_fall_back_to_substring_rules(self):
        self.assertEqual(get_encoding_for_language("THAI U"), "cp874")
        self.assertEqual(get_encoding_for_language("KOREAN POP"), "euc-kr")
        self.assertEqual(get_encoding_for_language("JAPAN ANIME"), "shift_jis")

    def test_vietnamese_variants(self):
        self.assertEqual(get_encoding_for_language("VIETNAM"), "iso-8859-1")
        self.assertEqual(get_encoding_for_language("VIETNAM (CALIFORNIA)"), "cp1258")
        self.assertEqual(get_encoding_for_language("VIETNAM U"), "utf-8")

    def test_unknown_falls_back_to_western_default(self):
        self.assertEqual(get_encoding_for_language("KLINGON"), utils.DEFAULT_CHARSET)

    def test_empty_label_is_legacy_vietnamese(self):
        self.assertEqual(get_encoding_for_language(""), "iso-8859-1")
        self.assertEqual(get_encoding_for_language(None), "iso-8859-1")

    def test_parsers_and_utils_agree(self):
        """Regression: the two decoders used to disagree on Thai/Uzbek/dialects."""
        labels = list(LANGUAGE_TO_CHARSET) + [
            "THAI U", "KOREAN POP", "GUANGDONG", "KLINGON", "", None, "JAPAN ANIME",
        ]
        for label in labels:
            self.assertEqual(
                get_encoding_for_language(label),
                utils.resolve_charset(label),
                f"encoders disagree for {label!r}",
            )


class TestTranslateText(unittest.TestCase):
    def test_cp1252(self):
        self.assertEqual(translate_text(b"Hello", "ENGLISH"), "Hello")

    def test_strips_trailing_nulls(self):
        self.assertEqual(translate_text(b"AB\x00\x00", "ENGLISH"), "AB")

    def test_shift_jis(self):
        raw = "こんにちは".encode("shift_jis")
        self.assertEqual(translate_text(raw, "JAPAN S"), "こんにちは")

    def test_thai(self):
        raw = "สวัสดี".encode("cp874")
        self.assertEqual(translate_text(raw, "THAI"), "สวัสดี")

    def test_declared_table_covers_common_languages(self):
        for lang in ("ENGLISH", "TAGALOG", "JAPAN U", "KOREAN U", "CHINA U", "VIETNAM U"):
            self.assertIn(lang, LANGUAGE_TO_CHARSET)


class TestSortKey(unittest.TestCase):
    def test_uppercases(self):
        self.assertEqual(normalize_sort_key("abc"), "ABC")

    def test_empty(self):
        self.assertEqual(normalize_sort_key(""), "")
        self.assertEqual(normalize_sort_key(None), "")


if __name__ == "__main__":
    unittest.main()
