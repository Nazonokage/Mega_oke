"""Centralized lifecycle, fade animations, idle auto-dismiss, click-outside, and
focus restoration for all secondary windows and overlays in MegaOke.

All timers and animations run on the Qt main thread and guard against stale
callbacks using per-entry monotonic generation counters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Optional

from PyQt5.QtCore import (
    QAbstractAnimation,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QTimer,
    QVariantAnimation,
    Qt,
    QEasingCurve,
)
from PyQt5.QtWidgets import QApplication, QDialog, QWidget


DEFAULT_AUTO_DISMISS_SEC = 10
FADE_IN_MS = 160
FADE_OUT_MS = 220


@dataclass
class _OverlayEntry:
    key: str
    is_open: Callable[[], bool]
    close_fn: Callable[[], None]
    widget: Optional[QWidget] = None
    rect_fn: Optional[Callable[[], Optional[QRect]]] = None
    toggle_rect_fn: Optional[Callable[[], Optional[QRect]]] = None
    set_opacity_fn: Optional[Callable[[float], None]] = None
    auto_dismiss: bool = True
    close_on_transition: bool = True
    click_outside_dismiss: bool = True
    modal: bool = False
    generation: int = 0
    fading_out: bool = False
    idle_timer: Optional[QTimer] = None
    anim: Optional[QVariantAnimation] = None
    extra_widgets: list = field(default_factory=list)


class SecondaryWindowManager(QObject):
    """Coordinates fade-in/out, 7s idle auto-dismiss, click-outside-to-exit,
    song-transition auto-close, and main-window focus restoration.
    """

    def __init__(self, main_window: QWidget, auto_dismiss_sec: int = DEFAULT_AUTO_DISMISS_SEC):
        super().__init__(main_window)
        self._main_window = main_window
        self._auto_dismiss_ms = self._clamp_ms(auto_dismiss_sec)
        self._entries: Dict[str, _OverlayEntry] = {}
        self._closing = False
        self._installed = False

    @staticmethod
    def _clamp_ms(sec) -> int:
        try:
            val = int(sec)
        except (TypeError, ValueError):
            val = DEFAULT_AUTO_DISMISS_SEC
        if val <= 0:
            return 0
        return max(1000, min(val * 1000, 120000))

    def set_auto_dismiss_seconds(self, sec: int) -> None:
        self._auto_dismiss_ms = self._clamp_ms(sec)
        # Update any currently running idle timers to reflect the new setting
        for entry in self._entries.values():
            if entry.auto_dismiss and entry.is_open() and not entry.fading_out:
                self._restart_idle_timer(entry)

    def auto_dismiss_seconds(self) -> int:
        return self._auto_dismiss_ms // 1000

    def install(self) -> None:
        if self._installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._installed = True

    def shutdown(self) -> None:
        self._closing = True
        for entry in self._entries.values():
            entry.generation += 1
            if entry.idle_timer is not None:
                entry.idle_timer.stop()
            if entry.anim is not None:
                entry.anim.stop()
        app = QApplication.instance()
        if app is not None and self._installed:
            try:
                app.removeEventFilter(self)
            except RuntimeError:
                pass
            self._installed = False

    def register(
        self,
        key: str,
        *,
        is_open: Callable[[], bool],
        close_fn: Callable[[], None],
        widget: Optional[QWidget] = None,
        rect_fn: Optional[Callable[[], Optional[QRect]]] = None,
        toggle_rect_fn: Optional[Callable[[], Optional[QRect]]] = None,
        set_opacity_fn: Optional[Callable[[float], None]] = None,
        auto_dismiss: bool = True,
        close_on_transition: bool = True,
        click_outside_dismiss: bool = True,
        modal: bool = False,
        extra_widgets: Optional[list] = None,
    ) -> None:
        timer = QTimer(self)
        timer.setSingleShot(True)
        entry = _OverlayEntry(
            key=key,
            is_open=is_open,
            close_fn=close_fn,
            widget=widget,
            rect_fn=rect_fn,
            toggle_rect_fn=toggle_rect_fn,
            set_opacity_fn=set_opacity_fn,
            auto_dismiss=auto_dismiss,
            close_on_transition=close_on_transition,
            click_outside_dismiss=click_outside_dismiss,
            modal=modal,
            idle_timer=timer,
            extra_widgets=list(extra_widgets or []),
        )
        gen_ref = entry

        def _on_timeout():
            if self._closing or gen_ref.fading_out or not gen_ref.is_open():
                return
            self.dismiss(key, animated=True, restore_focus=True)

        timer.timeout.connect(_on_timeout)
        self._entries[key] = entry

    def unregister(self, key: str) -> None:
        entry = self._entries.pop(key, None)
        if entry is None:
            return
        entry.generation += 1
        if entry.idle_timer is not None:
            entry.idle_timer.stop()
        if entry.anim is not None:
            entry.anim.stop()

    def notify_opened(self, key: str, animated: bool = True) -> None:
        entry = self._entries.get(key)
        if entry is None or self._closing:
            return
        entry.generation += 1
        entry.fading_out = False
        if entry.anim is not None:
            entry.anim.stop()
            entry.anim = None

        if animated:
            self._animate_opacity(entry, 0.0, 1.0, FADE_IN_MS, on_finished=None)
        else:
            self._apply_opacity(entry, 1.0)

        if entry.auto_dismiss:
            self._restart_idle_timer(entry)

    def reset_idle(self, key: str) -> None:
        entry = self._entries.get(key)
        if entry is None or self._closing or not entry.auto_dismiss:
            return
        if entry.fading_out or not entry.is_open():
            return
        self._restart_idle_timer(entry)

    def dismiss(self, key: str, animated: bool = True, restore_focus: bool = True) -> None:
        entry = self._entries.get(key)
        if entry is None or self._closing:
            return
        if entry.idle_timer is not None:
            entry.idle_timer.stop()
        if not entry.is_open():
            entry.fading_out = False
            return
        if entry.fading_out and animated:
            return

        entry.generation += 1
        gen = entry.generation

        if not animated:
            entry.fading_out = False
            if entry.anim is not None:
                entry.anim.stop()
                entry.anim = None
            try:
                entry.close_fn()
            finally:
                self._apply_opacity(entry, 1.0)
                if restore_focus:
                    self.restore_main_focus()
            return

        entry.fading_out = True

        def _finish_close():
            if self._closing or entry.generation != gen:
                return
            entry.fading_out = False
            try:
                if entry.is_open():
                    entry.close_fn()
            finally:
                self._apply_opacity(entry, 1.0)
                if restore_focus:
                    self.restore_main_focus()

        self._animate_opacity(entry, 1.0, 0.0, FADE_OUT_MS, on_finished=_finish_close)

    def dismiss_all_on_transition(self) -> None:
        """Immediately cancel timers and close all non-essential secondary
        windows/overlays on song transition, then restore main window focus."""
        if self._closing:
            return
        closed_any = False
        for key, entry in list(self._entries.items()):
            if not entry.close_on_transition:
                continue
            entry.generation += 1
            entry.fading_out = False
            if entry.idle_timer is not None:
                entry.idle_timer.stop()
            if entry.anim is not None:
                entry.anim.stop()
                entry.anim = None
            if entry.is_open():
                closed_any = True
                try:
                    entry.close_fn()
                except Exception:
                    pass
                self._apply_opacity(entry, 1.0)
        if closed_any or not self._has_active_modal():
            self.restore_main_focus()

    def restore_main_focus(self) -> None:
        if self._closing or self._main_window is None:
            return
        if self._has_active_modal():
            return
        try:
            if self._main_window.isVisible():
                self._main_window.raise_()
                self._main_window.activateWindow()
                self._main_window.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass

    def _has_active_modal(self) -> bool:
        for entry in self._entries.values():
            if entry.modal and entry.is_open():
                return True
        active_modal = QApplication.activeModalWidget()
        return active_modal is not None

    def _restart_idle_timer(self, entry: _OverlayEntry) -> None:
        if entry.idle_timer is None:
            return
        entry.idle_timer.stop()
        if self._auto_dismiss_ms > 0:
            entry.idle_timer.start(self._auto_dismiss_ms)

    def _apply_opacity(self, entry: _OverlayEntry, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if entry.set_opacity_fn is not None:
            try:
                entry.set_opacity_fn(clamped)
            except RuntimeError:
                pass
        elif entry.widget is not None:
            try:
                entry.widget.setWindowOpacity(clamped)
            except RuntimeError:
                pass

    def _animate_opacity(
        self,
        entry: _OverlayEntry,
        start: float,
        end: float,
        duration_ms: int,
        on_finished: Optional[Callable[[], None]],
    ) -> None:
        if entry.anim is not None:
            entry.anim.stop()
            entry.anim = None

        gen = entry.generation
        self._apply_opacity(entry, start)

        anim = QVariantAnimation(self)
        anim.setDuration(duration_ms)
        anim.setStartValue(float(start))
        anim.setEndValue(float(end))
        anim.setEasingCurve(QEasingCurve.OutCubic if end > start else QEasingCurve.InCubic)

        def _on_val(val):
            if self._closing or entry.generation != gen:
                return
            self._apply_opacity(entry, float(val))

        def _on_done():
            if entry.anim is anim:
                entry.anim = None
            if self._closing or entry.generation != gen:
                return
            if on_finished is not None:
                on_finished()

        anim.valueChanged.connect(_on_val)
        anim.finished.connect(_on_done)
        entry.anim = anim
        anim.start()

    # ── Global event filter: idle reset + click-outside-to-exit ──────────────

    def _widget_belongs_to_entry(self, obj: QObject, entry: _OverlayEntry) -> bool:
        if not isinstance(obj, QWidget):
            return False
        targets = []
        if entry.widget is not None:
            targets.append(entry.widget)
        targets.extend(entry.extra_widgets)
        for target in targets:
            if target is None:
                continue
            try:
                if obj is target or target.isAncestorOf(obj) or obj.window() is target:
                    return True
            except RuntimeError:
                continue
        return False

    def _global_pos_from_event(self, obj: QObject, event: QEvent) -> Optional[QPoint]:
        if hasattr(event, "globalPos"):
            try:
                return event.globalPos()
            except Exception:
                pass
        if isinstance(obj, QWidget) and hasattr(event, "pos"):
            try:
                return obj.mapToGlobal(event.pos())
            except Exception:
                pass
        return None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._closing:
            return False

        etype = event.type()
        is_interaction = etype in (
            QEvent.MouseMove,
            QEvent.HoverMove,
            QEvent.MouseButtonPress,
            QEvent.MouseButtonRelease,
            QEvent.Wheel,
            QEvent.KeyPress,
            QEvent.KeyRelease,
            QEvent.TouchBegin,
            QEvent.TouchUpdate,
        )
        if not is_interaction:
            return False

        # 1) Reset idle timer on any interaction inside an open secondary window
        for entry in list(self._entries.values()):
            if not entry.is_open() or entry.fading_out or not entry.auto_dismiss:
                continue
            if entry.widget is not None:
                if self._widget_belongs_to_entry(obj, entry):
                    self._restart_idle_timer(entry)
                elif etype in (QEvent.KeyPress, QEvent.KeyRelease) and entry.widget.isActiveWindow():
                    self._restart_idle_timer(entry)
            elif entry.rect_fn is not None:
                if etype in (QEvent.KeyPress, QEvent.KeyRelease):
                    # Keyboard input while a painted overlay (Search / SetupScreen) is open
                    self._restart_idle_timer(entry)
                else:
                    gpos = self._global_pos_from_event(obj, event)
                    rect = entry.rect_fn()
                    if gpos is not None and rect is not None and rect.contains(gpos):
                        self._restart_idle_timer(entry)

        # 2) Click-outside-to-exit for open non-modal secondary windows
        if (
            etype == QEvent.MouseButtonPress
            and not self._has_active_modal()
            and QApplication.activePopupWidget() is None
        ):
            gpos = self._global_pos_from_event(obj, event)
            if gpos is not None:
                for key, entry in list(self._entries.items()):
                    if (
                        not entry.click_outside_dismiss
                        or entry.modal
                        or not entry.is_open()
                        or entry.fading_out
                    ):
                        continue
                    # Never treat a click on the window's own toggle button as "outside"
                    if entry.toggle_rect_fn is not None:
                        trect = entry.toggle_rect_fn()
                        if trect is not None and trect.contains(gpos):
                            continue
                    if entry.widget is not None:
                        if self._widget_belongs_to_entry(obj, entry):
                            continue
                        try:
                            if entry.widget.frameGeometry().contains(gpos):
                                continue
                        except RuntimeError:
                            continue
                        self.dismiss(key, animated=True, restore_focus=True)
                    elif entry.rect_fn is not None:
                        rect = entry.rect_fn()
                        if rect is not None and not rect.contains(gpos):
                            self.dismiss(key, animated=True, restore_focus=True)

        return False
