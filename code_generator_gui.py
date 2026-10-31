"""
code_generator_gui.py — Operator tool for MegaOke voucher codes.

Top: three tier buttons (P5 / P10 / P15) — each makes one code, shown below.
Bottom: "Generate Grid PDF" — a printable, cut-out sheet of vouchers
(US Letter, exactly 1 page, 3 columns x 8 rows = 24 vouchers).

Keep this next to credits.py (it reuses SECRET_KEY, the alphabet, the
checksum and the tier table from there, so codes always match MegaOke).
No third-party packages needed — the PDF is written directly.

Run:  python code_generator_gui.py
"""

import os
import secrets
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from megaoke.core import credits

TIER_ORDER = ["A", "B", "C"]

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


# ── Minimal single-page PDF writer (built-in Courier fonts, no deps) ──────
def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_voucher_pdf(path: str, vouchers: list):
    """vouchers: list of (tier, code), row-major, at most COLS*ROWS items."""
    assert len(vouchers) <= COLS * ROWS, "grid is limited to one page"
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

    stream = "\n".join(ops).encode("latin-1")

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
         f"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> "
         f"/Contents 6 0 R >>").encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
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

        # Top: three tier buttons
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
        tk.Label(grid, text=f"Print sheet ({COLS * ROWS} vouchers, Letter):",
                 bg=BG, fg=FG, font=("Segoe UI", 11)).pack(side="left", padx=(0, 8))

        self._grid_choices = {"Mixed (P5 / P10 / P15)": None}
        for t in TIER_ORDER:
            self._grid_choices[f"All {_peso_label(t)} ({_songs_label(t)})"] = t
        self.grid_var = tk.StringVar(value=next(iter(self._grid_choices)))
        ttk.Combobox(grid, textvariable=self.grid_var, state="readonly", width=22,
                     values=list(self._grid_choices)).pack(side="left", padx=(0, 8))
        tk.Button(grid, text="Generate Grid PDF", command=self.generate_grid,
                  font=("Segoe UI", 10, "bold")).pack(side="left")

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
        only = self._grid_choices[self.grid_var.get()]
        vouchers = []
        for i in range(COLS * ROWS):
            # Mixed: column 1 = P5, column 2 = P10, column 3 = P15
            tier = only or TIER_ORDER[i % COLS]
            vouchers.append((tier, self._unique_code(tier)))

        default = time.strftime("megaoke_vouchers_%Y%m%d_%H%M%S.pdf")
        path = filedialog.asksaveasfilename(
            title="Save voucher sheet", defaultextension=".pdf",
            initialfile=default, filetypes=[("PDF", "*.pdf")])
        if not path:
            # Not saved: release the codes so they aren't "used up" for nothing
            for _t, code in vouchers:
                self._issued.discard(code)
            return
        try:
            build_voucher_pdf(path, vouchers)
        except Exception as e:
            messagebox.showerror("Could not save PDF", str(e))
            return
        self.info_var.set(f"Saved {os.path.basename(path)}")
        try:
            os.startfile(path)            # Windows: open in the default viewer
        except Exception:
            pass


if __name__ == "__main__":
    App().mainloop()
