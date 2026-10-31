"""
credits.py — Coin/credit top-up system for MegaOke.

How it works
------------
A customer pays an operator 10 or 15 pesos and is handed (or the
machine prints) a short code. Typing that code into MegaOke adds the
matching number of song credits:

    TIER A  -  P10  ->  2 songs
    TIER B  -  P15  ->  4 songs

Codes are produced OFFLINE by a separate generator program (a reference
Python version is at the bottom of this file; port the same algorithm to
C++ or C# so the generator ships as its own small exe, kept with the
operator — never installed on the karaoke PC). MegaOke never talks to
that generator over a network: both sides just know the same SECRET_KEY
and recompute the same checksum, so a code either checks out or it
doesn't.

Code format
-----------
    6 characters total, no dashes, e.g.   A7K2Q9

    position 0      TIER     A / B       (see TIERS below)
    positions 1-3   SERIAL   3 chars, random, makes every code unique
    positions 4-5   CHECK    2 chars, HMAC-SHA256(SECRET_KEY, TIER+SERIAL),
                             so a code can't be guessed or hand-edited into
                             another tier

Both SERIAL and CHECK are drawn from a 32-character alphabet with the
easily-confused characters removed (no 0/O, no 1/I/L), so a printed code
is easy to read and type correctly. 32^3 = 32,768 possible serials per
tier — plenty for a small operation, but if you're printing a very large
batch at once, generate with true randomness (as the reference generator
below does) rather than sequential serials, to keep collisions unlikely.

SECURITY NOTE
-------------
SECRET_KEY below is a placeholder. Before going live:
  1. Replace it with your own long random value.
  2. Put the exact same bytes in the C++/C# generator — if the two don't
     match byte-for-byte, every code it makes will be rejected as invalid.
  3. Keep the generator (and this key) off of customer-facing machines.
     A compiled exe is harder to read than a Python script, but it is not
     unbreakable — don't rely on it as the only safeguard if this machine
     is physically accessible to the public.
"""

import hashlib
import hmac
import json
import os
import time

# ── Shared secret — MUST match the generator exactly ───────────────────────
SECRET_KEY = b"CHANGE-ME-TO-A-LONG-RANDOM-SECRET-BEFORE-GOING-LIVE"

# 32-character alphabet, ambiguous characters removed (0/O, 1/I/L)
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

SERIAL_LEN = 3
CHECK_LEN = 2

TIERS = {
    "A": {"peso": 10, "songs": 2},
    "B": {"peso": 15, "songs": 4},
}


def _b32(data: bytes, length: int) -> str:
    """Map raw bytes onto _ALPHABET, `length` characters long."""
    return "".join(_ALPHABET[b % len(_ALPHABET)] for b in data[:length])


def _checksum(tier: str, serial: str) -> str:
    digest = hmac.new(SECRET_KEY, f"{tier}{serial}".encode("utf-8"),
                       hashlib.sha256).digest()
    return _b32(digest, CHECK_LEN)


CODE_LEN = 1 + SERIAL_LEN + CHECK_LEN  # 6


def format_code(tier: str, serial: str) -> str:
    """Build a plain 6-character code string from a tier + serial."""
    return f"{tier}{serial}{_checksum(tier, serial)}"


def validate_code(raw: str):
    """
    Check a code the customer typed in.
    Returns (ok, tier, songs, message).
    Expects exactly 6 letters/digits (dashes/spaces are stripped first,
    so "A7-K2-Q9" and "A7K2Q9" both work).
    """
    cleaned = "".join(ch for ch in raw.strip().upper() if ch.isalnum())

    if len(cleaned) != CODE_LEN:
        return False, None, None, f"Code must be {CODE_LEN} characters."

    tier = cleaned[0]
    if tier not in TIERS:
        return False, None, None, "Unrecognized code."

    serial = cleaned[1:1 + SERIAL_LEN]
    check = cleaned[1 + SERIAL_LEN:]

    expected = _checksum(tier, serial)
    if not hmac.compare_digest(expected, check):
        return False, None, None, "Invalid code."

    return True, tier, TIERS[tier]["songs"], "OK"


class CreditStore:
    """
    Persists vouchers as individual TICKETS, plus every redeemed code so a
    code can never be redeemed twice — even across app restarts.

    Each redeemed code becomes a ticket with its own number (#1, #2, ...)
    and its own remaining-song count. A customer who only sings 1 of the 3
    songs they paid for leaves the other 2 sitting on THEIR ticket, so the
    next customer's ticket is never mixed into (or eaten by) the leftovers.

    `balance` is simply the sum of every open ticket, so anything that only
    cares about "are there credits?" keeps working unchanged.
    """

    def __init__(self, path=None):
        self.path = path or os.path.join(os.path.expanduser("~"),
                                          "megaoke_credits.json")
        self._data = {"balance": 0, "redeemed": [], "history": [],
                      "tickets": [], "next_ticket": 1}
        # Ticket the operator picked in the dropdown. None = "Auto" (the
        # usual behaviour: oldest ticket that still has songs). Not saved.
        self.selected_id = None
        self.last_ticket_id = None     # ticket created by the last redeem()
        self.last_spent_id = None      # ticket charged by the last spend()
        self._load()
        self._migrate()

    # ── persistence ──────────────────────────────────────────────────────
    def _load(self):
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._data.update(data)
        except Exception:
            pass

    def _save(self):
        try:
            self._data["balance"] = self.balance
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2)
        except Exception:
            pass

    def _migrate(self):
        """Old files only had a single 'balance' number. Turn any leftover
        balance into one legacy ticket so nothing a customer paid for is lost."""
        tickets = self._data.get("tickets")
        if not isinstance(tickets, list):
            self._data["tickets"] = tickets = []
        old_balance = int(self._data.get("balance", 0) or 0)
        if not tickets and old_balance > 0:
            tid = int(self._data.get("next_ticket", 1))
            tickets.append({"id": tid, "code": "LEGACY", "tier": "-",
                            "total": old_balance, "remaining": old_balance,
                            "time": time.strftime("%Y-%m-%d %H:%M:%S")})
            self._data["next_ticket"] = tid + 1
            self._save()

    # ── reading ──────────────────────────────────────────────────────────
    @property
    def balance(self) -> int:
        return sum(int(t.get("remaining", 0)) for t in self._data["tickets"])

    def has_credit(self) -> bool:
        return self.balance > 0

    def tickets(self):
        """Open tickets (songs still left), oldest first."""
        return [dict(t) for t in self._data["tickets"]
                if int(t.get("remaining", 0)) > 0]

    def get_ticket(self, ticket_id):
        for t in self._data["tickets"]:
            if t["id"] == ticket_id and int(t.get("remaining", 0)) > 0:
                return dict(t)
        return None

    def default_ticket_id(self, holds=None):
        """The 'usual' ticket: the oldest one that still has a song that is
        not already reserved. `holds` = {ticket_id: songs already queued}."""
        holds = holds or {}
        for t in self._data["tickets"]:
            if int(t["remaining"]) - holds.get(t["id"], 0) > 0:
                return t["id"]
        return None

    @staticmethod
    def label(ticket) -> str:
        return f"#{ticket['id']}"

    # ── changing ─────────────────────────────────────────────────────────
    def redeem(self, raw_code: str):
        """Try to redeem a code. Returns (ok: bool, message: str).
        On success a new ticket is created (see last_ticket_id)."""
        ok, tier, songs, reason = validate_code(raw_code)
        if not ok:
            return False, reason

        cleaned = "".join(ch for ch in raw_code.strip().upper() if ch.isalnum())
        if cleaned in self._data["redeemed"]:
            return False, "That code has already been used."

        tid = int(self._data.get("next_ticket", 1))
        self._data["next_ticket"] = tid + 1
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._data["redeemed"].append(cleaned)
        self._data["tickets"].append({
            "id": tid, "code": cleaned, "tier": tier,
            "total": songs, "remaining": songs, "time": stamp,
        })
        self._data["history"].append({
            "code": cleaned, "tier": tier, "songs": songs,
            "peso": TIERS[tier]["peso"], "ticket": tid, "time": stamp,
        })
        self.last_ticket_id = tid
        self._save()
        return True, (f"Ticket #{tid}: +{songs} song{'s' if songs != 1 else ''} "
                       f"added (\u20b1{TIERS[tier]['peso']} code). "
                       f"Balance: {self.balance}")

    def spend(self, ticket_id=None) -> bool:
        """Spend one song on `ticket_id`. If that ticket is missing/empty (or
        None), the oldest open ticket pays instead. False if nothing is left."""
        target = None
        if ticket_id is not None:
            for t in self._data["tickets"]:
                if t["id"] == ticket_id and int(t["remaining"]) > 0:
                    target = t
                    break
        if target is None:
            for t in self._data["tickets"]:
                if int(t["remaining"]) > 0:
                    target = t
                    break
        if target is None:
            self.last_spent_id = None
            return False
        target["remaining"] = int(target["remaining"]) - 1
        self.last_spent_id = target["id"]
        self._prune()
        self._save()
        return True

    def close_ticket(self, ticket_id) -> int:
        """Forfeit whatever is left on a ticket (customer walked away).
        Returns how many songs were dropped."""
        for t in self._data["tickets"]:
            if t["id"] == ticket_id and int(t["remaining"]) > 0:
                dropped = int(t["remaining"])
                t["remaining"] = 0
                self._data["history"].append({
                    "ticket": ticket_id, "forfeited": dropped,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S")})
                self._prune()
                self._save()
                return dropped
        return 0

    def _prune(self):
        """Drop used-up tickets and clear a dropdown pick that no longer exists."""
        self._data["tickets"] = [t for t in self._data["tickets"]
                                 if int(t.get("remaining", 0)) > 0]
        if self.selected_id is not None and not any(
                t["id"] == self.selected_id for t in self._data["tickets"]):
            self.selected_id = None


# ─────────────────────────────────────────────────────────────────────────
# Reference generator — for testing, and as the exact spec to port to the
# standalone C++/C# tool. It needs nothing from the rest of this app: just
# SECRET_KEY, _ALPHABET, TIERS and the HMAC formula above.
# ─────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    import secrets

    def random_serial():
        raw = secrets.token_bytes(8)
        return _b32(raw, SERIAL_LEN)

    ap = argparse.ArgumentParser(
        description="Generate MegaOke credit codes (reference implementation).")
    ap.add_argument("tier", choices=sorted(TIERS), help="A=P10 B=P15")
    ap.add_argument("-n", "--count", type=int, default=1,
                     help="how many codes to generate")
    args = ap.parse_args()

    for _ in range(args.count):
        serial = random_serial()
        print(format_code(args.tier, serial))
