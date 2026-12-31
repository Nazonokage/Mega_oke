"""Coin mode, voucher redemption, and ticket-picker mixin for KaraokeApp."""

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QComboBox, QInputDialog, QLineEdit, QMessageBox

from megaoke.core import credits
from megaoke.core.config import RESOLUTION_PRESETS


class CoinVoucherMixin:
    """Encapsulates coin-mode gating, voucher entry, and ticket management."""

    def coin_mode_enabled(self) -> bool:
        return bool(self.settings.get('coin_mode_enabled', False))

    def _fkeys_locked(self) -> bool:
        """Coin Mode with no credits and no song playing: F1-F12 are
        disabled until a voucher is accepted."""
        return (
            self.coin_mode_enabled()
            and not self.credits.has_credit()
            and not self.painter.show_lyrics
        )

    def _voucher_tiers_text(self) -> str:
        """'₱5/₱10/₱15' built from credits.TIERS, so prices never go stale."""
        return "/".join(f"\u20b1{t['peso']}" for t in credits.TIERS.values())

    def _voucher_key_name(self) -> str:
        seq = self.key_bindings.get("key_voucher")
        return seq.toString() if seq and not seq.isEmpty() else "Ctrl+V"

    def _ticket_holds(self) -> dict:
        """{ticket_id: songs already waiting in the queue for that ticket}."""
        open_tickets = self.credits.tickets()
        valid = {t['id'] for t in open_tickets}
        holds, untagged = {}, 0
        try:
            entries = list(self.song_queue.entries())
        except Exception:
            entries = []
        for e in entries:
            tid = getattr(e, 'ticket_id', None)
            if tid in valid:
                holds[tid] = holds.get(tid, 0) + 1
            else:
                untagged += 1
        for t in open_tickets:
            if not untagged:
                break
            free = max(t['remaining'] - holds.get(t['id'], 0), 0)
            take = min(free, untagged)
            if take:
                holds[t['id']] = holds.get(t['id'], 0) + take
                untagged -= take
        return holds

    def _resolve_reserve_ticket(self):
        """-> (ticket_id | None, reason). Dropdown pick first; Auto otherwise."""
        holds = self._ticket_holds()
        sel = self.credits.selected_id
        if sel is not None:
            t = self.credits.get_ticket(sel)
            if t is not None:
                if t['remaining'] - holds.get(sel, 0) > 0:
                    return sel, ""
                return None, "selected_full"
        tid = self.credits.default_ticket_id(holds)
        return (tid, "") if tid is not None else (None, "none")

    def _coin_can_reserve(self) -> bool:
        self._reserve_ticket = None
        self._reserve_block = ""
        if not self.coin_mode_enabled():
            return True
        tid, reason = self._resolve_reserve_ticket()
        self._reserve_ticket, self._reserve_block = tid, reason
        return tid is not None

    def _notify_no_credit_reserve(self):
        if self._reserve_block == "selected_full":
            self.log_to_status(
                f"Ticket #{self.credits.selected_id} has no unreserved songs left. "
                f"Pick another ticket ({self._ticket_key_name()}) or insert a voucher "
                f"({self._voucher_key_name()})."
            )
        elif self.credits.balance <= 0:
            self.log_to_status(
                "No credits left — can't reserve. Insert a voucher "
                f"when the current song ends ({self._voucher_key_name()})."
            )
        else:
            self.log_to_status(
                "All remaining credits are already reserved. "
                f"Insert a voucher to add more songs ({self._voucher_key_name()})."
            )

    def _ticket_key_name(self) -> str:
        seq = self.key_bindings.get("key_ticket_next")
        return seq.toString() if seq and not seq.isEmpty() else "Ctrl+T"

    def _queue_entry_ids(self) -> set:
        try:
            return {id(e) for e in self.song_queue.entries()}
        except Exception:
            return set()

    def _tag_new_queue_entry(self, before_ids: set):
        """Stamp the entry that was just queued with the ticket paying for it."""
        tid = getattr(self, '_reserve_ticket', None)
        if tid is None:
            return
        try:
            new = [e for e in self.song_queue.entries() if id(e) not in before_ids]
            if len(new) == 1:
                new[0].ticket_id = tid
        except Exception:
            pass
        self._refresh_ticket_picker(force=True)

    def _ticket_log_suffix(self) -> str:
        tid = getattr(self, '_reserve_ticket', None)
        if tid is None or not self.coin_mode_enabled():
            return ""
        t = self.credits.get_ticket(tid)
        if not t:
            return ""
        free = t['remaining'] - self._ticket_holds().get(tid, 0)
        return f" (Ticket #{tid}, {max(free, 0)} left to reserve)"

    def _build_ticket_picker(self):
        self._ticket_sig = None
        self.ticket_picker = QComboBox(self)
        self.ticket_picker.setFocusPolicy(Qt.NoFocus)
        self.ticket_picker.setMinimumWidth(250)
        self.ticket_picker.setStyleSheet(
            "QComboBox{background: rgba(0,0,0,190); color:#FFD24C;"
            "border:2px solid #FFD24C; border-radius:8px; padding:4px 10px;"
            "font-family:'Courier New',monospace; font-weight:bold; font-size:15px;}"
            "QComboBox::drop-down{border:0; width:22px;}"
            "QComboBox QAbstractItemView{background:#111; color:#FFD24C;"
            "selection-background-color:#FFD24C; selection-color:#000;"
            "font-family:'Courier New',monospace; font-size:15px;}"
        )
        self.ticket_picker.activated[int].connect(self._on_ticket_picked)
        self.ticket_picker.hide()
        self._ticket_picker_timer = QTimer(self)
        self._ticket_picker_timer.setInterval(600)
        self._ticket_picker_timer.timeout.connect(self._refresh_ticket_picker)
        self._ticket_picker_timer.start()

    def _reposition_ticket_picker(self):
        pk = getattr(self, 'ticket_picker', None)
        if pk is None:
            return
        pk.adjustSize()
        x = max(0, self.width() - pk.width() - 16)
        y = min(self.height() - pk.height() - 8, self.height() // 2 + 40)
        pk.move(x, max(0, y))
        pk.raise_()

    def ticket_picker_model(self):
        tickets = self.credits.tickets() if self.coin_mode_enabled() else []
        if not tickets:
            return [], 0
        holds = self._ticket_holds()
        sel = self.credits.selected_id
        auto_id = self.credits.default_ticket_id(holds)
        auto_txt = "Auto"
        if auto_id is not None:
            at = self.credits.get_ticket(auto_id)
            auto_txt = f"Auto > #{auto_id} ({at['remaining'] - holds.get(auto_id, 0)} free)"
        items = [(auto_txt, None)]
        cur = 0
        for t in tickets:
            held = holds.get(t['id'], 0)
            txt = f"#{t['id']}  {t['code']}  {t['remaining']}/{t['total']} left"
            if held:
                txt += f"  ({held} queued)"
            items.append((txt, t['id']))
            if t['id'] == sel:
                cur = len(items) - 1
        return items, cur

    def select_ticket(self, tid):
        self.credits.selected_id = tid
        self.log_to_status(
            "Ticket: Auto (oldest first)" if tid is None else f"Reserving on Ticket #{tid}"
        )
        self._refresh_ticket_picker(force=True)

    def _remote_hosts_tickets(self):
        win = getattr(self, 'remote_window', None)
        return win if (getattr(self, 'is_projector_mode', False) and win is not None and win.isVisible()) else None

    def _refresh_ticket_picker(self, force=False):
        pk = getattr(self, 'ticket_picker', None)
        if pk is None:
            return
        remote = self._remote_hosts_tickets()
        if remote is not None:
            if pk.isVisible():
                pk.hide()
            try:
                remote.refresh_tickets(force=force)
            except Exception:
                pass
            return
        if pk.isVisible():
            pk.hide()
        self._ticket_sig = None

    def _on_ticket_picked(self, idx):
        self.select_ticket(self.ticket_picker.itemData(idx))
        self.setFocus()

    def cycle_ticket(self):
        if not self.coin_mode_enabled():
            self.log_to_status("Coin Mode is off (Free Mode) — no tickets.")
            return
        ids = [None] + [t['id'] for t in self.credits.tickets()]
        if len(ids) == 1:
            self.log_to_status("No open tickets — insert a voucher first.")
            return
        cur = self.credits.selected_id
        nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else None
        self.credits.selected_id = nxt
        self.log_to_status(
            "Ticket: Auto (oldest first)" if nxt is None else f"Reserving on Ticket #{nxt}"
        )
        self._refresh_ticket_picker(force=True)

    def _on_voucher_screen(self) -> bool:
        if not self.coin_mode_enabled():
            return False
        return self.voucher_entry_active or self._fkeys_locked()

    def _ask_setup_password(self) -> bool:
        expected = str(self.settings.get('setup_password', '0000') or '0000')
        text, ok = QInputDialog.getText(
            self, "Setup", "Enter setup password:", QLineEdit.Password
        )
        if not ok:
            return False
        if text == expected:
            return True
        self.log_to_status("Wrong password.")
        QMessageBox.warning(self, "Setup", "Wrong password.")
        return False

    def refresh_coin_mode_ui(self):
        if not self.coin_mode_enabled():
            if self.voucher_entry_active:
                self.voucher_entry_active = False
                self.voucher_input_buffer = ""
                self._set_voucher_bgv_hold(False)
            self.current_song_code_input = ""
        self._update_credit_counter()
        if (
            not self.painter.show_lyrics
            and not self.voucher_entry_active
            and not self.search_active
            and self.painter.idle_text not in ("Loading", "Next Song")
        ):
            self.painter.idle_text = self._idle_prompt_text()
            self.painter.idle_mode = 'SELECT'
            self.painter.set_idle_state(True)
            if self.coin_mode_enabled() and not self.credits.has_credit():
                self.painter.set_voucher_display("", "Type your code, press ENTER")
            else:
                self.update_idle_display()

    def set_coin_mode(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.coin_mode_enabled():
            return
        self.settings['coin_mode_enabled'] = enabled
        self.save_config()
        self.log_to_status(f"Coin Mode {'ENABLED' if enabled else 'DISABLED (Free Mode)'}.")
        self.refresh_coin_mode_ui()

    def toggle_coin_mode(self):
        self.set_coin_mode(not self.coin_mode_enabled())

    def _update_credit_counter(self):
        lbl = getattr(self, 'credit_counter_label', None)
        if lbl is not None:
            lbl.hide()
        self.painter.set_credit_display(
            bool(self.coin_mode_enabled() and getattr(self, 'is_projector_mode', False)),
            self.credits.balance,
        )
        self._refresh_remote_window()
        self._refresh_ticket_picker(force=True)

    def _reposition_credit_counter(self):
        lbl = getattr(self, 'credit_counter_label', None)
        if lbl is None:
            return
        margin = 16
        x = max(0, self.width() - lbl.width() - margin)
        y = max(0, (self.height() - lbl.height()) // 2)
        lbl.move(x, y)
        lbl.raise_()

    def _show_insert_code_idle(self):
        self.current_song_code_input = ""
        self.voucher_input_buffer = ""
        self.painter.idle_text = "Enter Voucher"
        self.painter.idle_mode = 'SELECT'
        self.painter.set_idle_state(True)
        self.painter.set_voucher_display("", "Type your code, press ENTER")
        self._resume_bg_video()
        self._update_credit_counter()

    def toggle_voucher_entry(self):
        if not self.coin_mode_enabled():
            self.log_to_status("Coin Mode is off (Free Mode) — no voucher needed.")
            return
        if self.voucher_entry_active:
            self._cancel_voucher_entry()
        else:
            self._start_voucher_entry()

    def _voucher_entry_allowed(self) -> bool:
        if self.painter.show_lyrics or self.painter.ui_state != 'IDLE':
            return False
        if self.painter.idle_text in ("Loading", "Next Song"):
            return False
        if self.loading_timer.isActive() or self.next_song_timer.isActive():
            return False
        return True

    def _abort_voucher_entry(self):
        if self.voucher_entry_active or getattr(self, '_voucher_bgv_hold', False):
            self.voucher_entry_active = False
            self.voucher_input_buffer = ""
            self._set_voucher_bgv_hold(False)

    def _start_voucher_entry(self):
        if self.voucher_entry_active:
            return
        if not self._voucher_entry_allowed():
            if self.painter.show_lyrics:
                self.log_to_status("Stop or finish the current song to insert a voucher.")
            return
        self.voucher_entry_active = True
        self.voucher_input_buffer = ""
        self.painter.idle_mode = 'SELECT'
        self._refresh_voucher_display()

    def _cancel_voucher_entry(self):
        self.voucher_entry_active = False
        self.voucher_input_buffer = ""
        self._set_voucher_bgv_hold(False)
        if self.credits.has_credit():
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
        else:
            self._show_insert_code_idle()

    def _refresh_voucher_display(self):
        self.painter.idle_text = "Enter Voucher"
        self.painter.set_idle_state(True)
        self.painter.set_voucher_display(
            self.voucher_input_buffer, "Type code, press ENTER"
        )

    def handle_voucher_input(self, key, text):
        if key == Qt.Key_Escape:
            self._cancel_voucher_entry()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._submit_voucher_entry()
            return
        if key == Qt.Key_Backspace:
            self.voucher_input_buffer = self.voucher_input_buffer[:-1]
            self._refresh_voucher_display()
            return
        if text and len(text) == 1 and text.isprintable():
            ch = text.upper()
            if ch.isalnum() and len(self.voucher_input_buffer) < credits.CODE_LEN:
                self.voucher_input_buffer += ch
                self._refresh_voucher_display()

    def _submit_voucher_entry(self):
        code = self.voucher_input_buffer
        self.voucher_entry_active = False
        self.voucher_input_buffer = ""

        if not code:
            self._cancel_voucher_entry()
            return

        ok, message = self.credits.redeem(code)
        self.log_to_status(message)
        if ok:
            self._notify_remote_voucher(True, credits.validate_code(code)[2], message)
        self.painter.set_voucher_display("", "")
        self._update_credit_counter()
        self._set_voucher_bgv_hold(False)

        if ok:
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
            res_key = self.settings.get('video_resolution', '720p')
            self.start_video_playback(
                force_restart=True,
                max_height=RESOLUTION_PRESETS.get(res_key, 720),
                show_overlay=False,
            )
        else:
            self.painter.idle_text = "Enter Voucher"
            self.painter.set_voucher_display("", message, error=True)
            QTimer.singleShot(2000, self._return_to_idle_prompt)

    def _notify_remote_voucher(self, ok, songs, message):
        win = getattr(self, 'remote_window', None)
        if win is not None:
            try:
                win.on_voucher_result(bool(ok), int(songs or 0), message)
            except Exception:
                pass

    def redeem_voucher_code(self, raw_code):
        if not self.coin_mode_enabled():
            msg = "Coin Mode is off (Free Mode) - no voucher needed."
            self._notify_remote_voucher(False, 0, msg)
            return False, msg
        code = "".join(ch for ch in (raw_code or "").upper() if ch.isalnum())
        was_locked = not self.credits.has_credit()
        songs = credits.validate_code(code)[2] or 0
        ok, message = self.credits.redeem(code)
        self.log_to_status(message)
        self._update_credit_counter()
        if ok and self._voucher_entry_allowed():
            self._abort_voucher_entry()
            self.painter.set_voucher_display("", "")
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
            if was_locked:
                res_key = self.settings.get('video_resolution', '720p')
                self.start_video_playback(
                    force_restart=True,
                    max_height=RESOLUTION_PRESETS.get(res_key, 720),
                    show_overlay=False,
                )
        self._notify_remote_voucher(ok, songs if ok else 0, message)
        return ok, message

    def _return_to_idle_prompt(self):
        if self.voucher_entry_active:
            return
        if self.credits.has_credit():
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
        else:
            self._show_insert_code_idle()
