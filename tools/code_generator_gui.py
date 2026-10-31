"""
code_generator_gui.py — Operator tool for MegaOke voucher codes.

Top: two tier buttons (P10 / P15) — each makes one code, shown below.
Bottom: "Generate Grid PDF" — a printable, cut-out sheet of vouchers
(US Letter, 3 columns x 8 rows = 24 vouchers per page, as many pages
as you choose).

It reuses megaoke/core/credits.py (SECRET_KEY, alphabet, checksum, tier table),
so codes always match the player. No third-party packages needed — the PDF is
written directly.

Run from the repo root:  python tools\\code_generator_gui.py
"""

import os
import secrets
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# This file lives one level below the package, so add the repo root before
# importing it — otherwise "python tools\code_generator_gui.py" fails with
# ModuleNotFoundError: No module named 'megaoke'.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from megaoke.core import credits  # noqa: E402

TIER_ORDER = ["A", "B"]
MAX_PAGES = 50

BG = "#1e1e2e"
FG = "#ffffff"
ACCENT = "#ffd700"

# ── Grid layout (US Letter, points: 72 pt = 1 inch) ───────────────────────
PAGE_W, PAGE_H = 612, 792
MARGIN = 36                      # 0.5 in
COLS, ROWS = 3, 8                # 24 vouchers per page
CELL_W = (PAGE_W - 2 * MARGIN) / COLS
CELL_H = (PAGE_H - 2 * MARGIN) / ROWS


def _peso_label(tier: str) -> str:
    return f"P{credits.TIERS[tier]['peso']}"


def _songs_label(tier: str) -> str:
    n = credits.TIERS[tier]["songs"]
    return f"{n} song{'s' if n != 1 else ''}"


# ── Minimal multi-page PDF writer (built-in Courier fonts, no deps) ──────
def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _page_ops(vouchers: list, page_no: int, page_count: int) -> bytes:
    """Content stream for one page of up to COLS*ROWS vouchers."""
    ops = []

    def text_centered(cx, y, s, size, font):
        # Courier is monospace: every glyph is exactly 0.6 em wide.
        w = 0.6 * size * len(s)
        ops.append(f"BT /{font} {size} Tf {cx - w / 2:.2f} {y:.2f} Td "
                   f"({_esc(s)}) Tj ET")

    # Dashed cut lines (full grid)
    ops.append("0.55 G 0.6 w [4 3] 0 d")
    for c in range(COLS + 1):
        x = MARGIN + c * CELL_W
        ops.append(f"{x:.2f} {MARGIN:.2f} m {x:.2f} {PAGE_H - MARGIN:.2f} l S")
    for r in range(ROWS + 1):
        y = MARGIN + r * CELL_H
        ops.append(f"{MARGIN:.2f} {y:.2f} m {PAGE_W - MARGIN:.2f} {y:.2f} l S")
    ops.append("[] 0 d 0 G")

    for i, (tier, code) in enumerate(vouchers):
        r, c = divmod(i, COLS)
        x0 = MARGIN + c * CELL_W
        y0 = PAGE_H - MARGIN - (r + 1) * CELL_H      # bottom of this cell
        cx = x0 + CELL_W / 2
        text_centered(cx, y0 + CELL_H - 20, "MEGAOKE VOUCHER", 9, "F2")
        text_centered(cx, y0 + CELL_H / 2 - 8, code, 30, "F2")
        text_centered(cx, y0 + 22,
                      f"{_peso_label(tier)} = {_songs_label(tier)}", 11, "F1")
        text_centered(cx, y0 + 9, "single use", 7, "F1")

    # Page number in the bottom margin (outside the cut grid)
    if page_count > 1:
        text_centered(PAGE_W / 2, 18, f"Page {page_no} of {page_count}", 8, "F1")

    return "\n".join(ops).encode("latin-1")


def build_voucher_pdf(path: str, pages: list):
    """pages: list of pages; each page is a list of (tier, code), row-major,
    at most COLS*ROWS items. Writes one PDF page per entry."""
    if not pages:
        raise ValueError("Nothing to print.")
    for pg in pages:
        assert len(pg) <= COLS * ROWS, "too many vouchers for one page"
    n = len(pages)

    # Object layout: 1 Catalog, 2 Pages, 3 F1, 4 F2,
    # then for each page k: (5 + 2k) Page, (6 + 2k) Contents
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [%s] /Count %d >>" % (
            " ".join(f"{5 + 2 * k} 0 R" for k in range(n)), n)).encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
    ]
    for k, pg in enumerate(pages):
        stream = _page_ops(pg, k + 1, n)
        objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
                     f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                     f"/Contents {6 + 2 * k} 0 R >>").encode("latin-1"))
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream
                    + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for num, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % num + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))

    with open(path, "wb") as f:
        f.write(out)


# ── GUI ───────────────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MegaOke Voucher Generator")
        self.configure(bg=BG)
        self.resizable(False, False)

        self._issued = set()  # never hand out the same code twice per session

        # Top: tier buttons
        top = tk.Frame(self, bg=BG)
        top.pack(padx=16, pady=(16, 8))
        for tier in TIER_ORDER:
            tk.Button(
                top, text=f"\u20b1{credits.TIERS[tier]['peso']}\n{_songs_label(tier)}",
                width=10, height=3, font=("Segoe UI", 14, "bold"),
                command=lambda t=tier: self.generate(t),
            ).pack(side="left", padx=6)

        # Below: the code
        self.code_var = tk.StringVar(value="------")
        self.code_label = tk.Label(
            self, textvariable=self.code_var, bg=BG, fg=ACCENT,
            font=("Consolas", 56, "bold"), width=8, cursor="hand2")
        self.code_label.pack(padx=16, pady=(8, 0))
        self.code_label.bind("<Button-1>", lambda _e: self.copy())

        self.info_var = tk.StringVar(value="Press a button to make a code")
        tk.Label(self, textvariable=self.info_var, bg=BG, fg=FG,
                 font=("Segoe UI", 11)).pack(pady=(0, 4))
        tk.Button(self, text="Copy", width=12, command=self.copy).pack(pady=(0, 10))

        # Printable grid
        tk.Frame(self, bg="#444466", height=1).pack(fill="x", padx=16, pady=4)
        grid = tk.Frame(self, bg=BG)
        grid.pack(padx=16, pady=(6, 16))
        tk.Label(grid, text="Print sheet (Letter, 24 per page):",
                 bg=BG, fg=FG, font=("Segoe UI", 11)).grid(row=0, column=0,
                 columnspan=4, sticky="w", pady=(0, 6))

        self._grid_choices = {"Mixed (P10 / P15)": None}
        for t in TIER_ORDER:
            self._grid_choices[f"All {_peso_label(t)} ({_songs_label(t)})"] = t
        self.grid_var = tk.StringVar(value=next(iter(self._grid_choices)))
        ttk.Combobox(grid, textvariable=self.grid_var, state="readonly", width=22,
                     values=list(self._grid_choices)).grid(row=1, column=0, padx=(0, 10))

        tk.Label(grid, text="Pages:", bg=BG, fg=FG,
                 font=("Segoe UI", 11)).grid(row=1, column=1, padx=(0, 4))
        self.pages_var = tk.IntVar(value=1)
        tk.Spinbox(grid, from_=1, to=MAX_PAGES, width=4, textvariable=self.pages_var,
                   font=("Segoe UI", 11)).grid(row=1, column=2, padx=(0, 10))

        tk.Button(grid, text="Generate Grid PDF", command=self.generate_grid,
                  font=("Segoe UI", 10, "bold")).grid(row=1, column=3)

    # ── single code ───────────────────────────────────────────────────────
    def _unique_code(self, tier: str) -> str:
        # 32^3 serials per tier; retry on the rare repeat
        for _ in range(1000):
            serial = credits._b32(secrets.token_bytes(8), credits.SERIAL_LEN)
            code = credits.format_code(tier, serial)
            if code not in self._issued:
                self._issued.add(code)
                return code
        raise RuntimeError("Could not find an unused code.")

    def generate(self, tier: str):
        code = self._unique_code(tier)
        self.code_var.set(code)
        info = credits.TIERS[tier]
        self.info_var.set(f"\u20b1{info['peso']} \u2192 {_songs_label(tier)}")
        self.copy(silent=True)

    def copy(self, silent=False):
        code = self.code_var.get()
        if "-" in code:
            return
        self.clipboard_clear()
        self.clipboard_append(code)
        if not silent:
            self.info_var.set(f"{code} copied")

    # ── printable grid ────────────────────────────────────────────────────
    def generate_grid(self):
        try:
            n_pages = int(self.pages_var.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Pages", "Enter a whole number of pages.")
            return
        if not 1 <= n_pages <= MAX_PAGES:
            messagebox.showerror("Pages", f"Pages must be between 1 and {MAX_PAGES}.")
            return

        per_page = COLS * ROWS
        only = self._grid_choices[self.grid_var.get()]
        pages, issued_now = [], []
        for _p in range(n_pages):
            page = []
            for i in range(per_page):
                # Mixed: on every page, top half = first tier, bottom half = second
                tier = only or TIER_ORDER[i * len(TIER_ORDER) // per_page]
                code = self._unique_code(tier)
                issued_now.append(code)
                page.append((tier, code))
            pages.append(page)

        default = time.strftime("megaoke_vouchers_%Y%m%d_%H%M%S.pdf")
        path = filedialog.asksaveasfilename(
            title="Save voucher sheet", defaultextension=".pdf",
            initialfile=default, filetypes=[("PDF", "*.pdf")])
        if not path:
            # Not saved: release the codes so they aren't "used up" for nothing
            for code in issued_now:
                self._issued.discard(code)
            return
        try:
            build_voucher_pdf(path, pages)
        except Exception as e:
            messagebox.showerror("Could not save PDF", str(e))
            return
        self.info_var.set(f"Saved {os.path.basename(path)} "
                          f"({n_pages} page{'s' if n_pages != 1 else ''}, "
                          f"{n_pages * per_page} vouchers)")
        try:
            os.startfile(path)            # Windows: open in the default viewer
        except Exception:
            pass


if __name__ == "__main__":
    App().mainloop()
