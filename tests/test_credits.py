"""Voucher codes and the ticket/balance ledger — the money path."""
import os
import tempfile
import unittest

from megaoke.core import credits


class TestVoucherCodes(unittest.TestCase):
    def test_format_and_validate(self):
        code = credits.format_code("A", "7K2")
        self.assertEqual(len(code), credits.CODE_LEN)
        ok, tier, songs, message = credits.validate_code(code)
        self.assertTrue(ok, message)
        self.assertEqual(tier, "A")
        self.assertEqual(songs, credits.TIERS["A"]["songs"])

    def test_validation_accepts_dashes_and_lowercase(self):
        code = credits.format_code("B", "9XY").lower()
        hyphenated = f"{code[0]}-{code[1:4]}-{code[4:]}"
        self.assertTrue(credits.validate_code(hyphenated)[0])

    def test_validation_rejects_wrong_length_and_bad_checksum(self):
        self.assertFalse(credits.validate_code("A7K")[0])
        code = credits.format_code("A", "7K2")
        tampered = code[:5] + ("Z" if code[5] != "Z" else "Y")
        self.assertFalse(credits.validate_code(tampered)[0])

    def test_validation_rejects_unknown_tier(self):
        code = credits.format_code("A", "7K2")
        self.assertFalse(credits.validate_code("Q" + code[1:])[0])


class TestCreditStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "credits.json")
        self.store = credits.CreditStore(path=self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_starts_empty(self):
        self.assertEqual(self.store.balance, 0)
        self.assertFalse(self.store.has_credit())
        self.assertFalse(self.store.spend())

    def test_redeem_creates_ticket_with_songs(self):
        ok, message = self.store.redeem(credits.format_code("B", "ABC"))
        self.assertTrue(ok, message)
        self.assertEqual(self.store.balance, credits.TIERS["B"]["songs"])
        self.assertEqual(len(self.store.tickets()), 1)

    def test_code_cannot_be_redeemed_twice(self):
        code = credits.format_code("A", "XYZ")
        self.assertTrue(self.store.redeem(code)[0])
        ok, message = self.store.redeem(code)
        self.assertFalse(ok)
        self.assertIn("already", message.lower())

    def test_spend_decrements_the_oldest_ticket_first(self):
        self.store.redeem(credits.format_code("A", "AAA"))   # 2 songs
        self.store.redeem(credits.format_code("B", "BBB"))   # 4 songs
        first_id = self.store.tickets()[0]["id"]
        self.assertTrue(self.store.spend())
        self.assertEqual(self.store.get_ticket(first_id)["remaining"], 1)
        self.assertEqual(self.store.balance, 5)

    def test_spend_until_exhausted(self):
        self.store.redeem(credits.format_code("A", "AAA"))
        for _ in range(credits.TIERS["A"]["songs"]):
            self.assertTrue(self.store.spend())
        self.assertFalse(self.store.spend())
        self.assertEqual(self.store.balance, 0)

    def test_persistence_across_instances(self):
        self.store.redeem(credits.format_code("B", "ZZZ"))
        self.assertEqual(self.store.balance, 4)
        reloaded = credits.CreditStore(path=self.path)
        self.assertEqual(reloaded.balance, 4)
        self.assertFalse(reloaded.redeem(credits.format_code("B", "ZZZ"))[0])

    def test_close_ticket_forfeits_remaining(self):
        self.store.redeem(credits.format_code("B", "KKK"))
        ticket_id = self.store.tickets()[0]["id"]
        dropped = self.store.close_ticket(ticket_id)
        self.assertEqual(dropped, credits.TIERS["B"]["songs"])
        self.assertEqual(self.store.balance, 0)


if __name__ == "__main__":
    unittest.main()
