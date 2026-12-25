"""Compact icon controls and a separate, reusable upcoming-song window."""
import math
import time
from megaoke.ui.panel_theme import PANEL_BACKGROUND
from PyQt5.QtCore import Qt, QSize, QPointF, pyqtSignal, QRectF, QTimer
from PyQt5.QtGui import QIcon, QPixmap, QPainter, QPen, QColor, QPolygonF, QPalette, QBrush
from PyQt5.QtWidgets import QWidget, QDialog, QPushButton, QLabel, QListWidget, QListWidgetItem, QAbstractItemView, QHBoxLayout, QVBoxLayout


def _icon(kind):
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor('#82e7e3'), 2.4))
    if kind == 'search':
        painter.drawEllipse(5, 4, 17, 17)
        painter.drawLine(21, 20, 28, 27)
    else:
        points = []
        for step in range(32):
            angle = step * math.pi / 16
            radius = 12 if step % 4 in (0, 1) else 9
            points.append(QPointF(16 + radius * math.cos(angle), 16 + radius * math.sin(angle)))
        painter.drawPolygon(QPolygonF(points))
        painter.drawEllipse(11, 11, 10, 10)
    painter.end()
    return QIcon(pixmap)


class _QueueWindow(QDialog):
    delete_requested = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and event.modifiers() == Qt.NoModifier:
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(91, 156, 173, 160), 1))
        painter.setBrush(PANEL_BACKGROUND)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),12,12)
        painter.end()

class _QueueList(QListWidget):
    reordered = pyqtSignal()
    delete_requested = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and event.modifiers() == Qt.NoModifier:
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def dropEvent(self, event):
        before = self.slot_order()
        super().dropEvent(event)
        if event.isAccepted() and self.slot_order() != before:
            self.reordered.emit()

    def slot_order(self):
        return [self.item(row).data(Qt.UserRole) for row in range(self.count())]


class PlaybackControls(QWidget):
    search_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    queue_opening = pyqtSignal()
    queue_opened = pyqtSignal()
    queue_closing = pyqtSignal()
    pause_requested = pyqtSignal()
    next_requested = pyqtSignal()
    queue_reordered = pyqtSignal(object)
    remove_requested = pyqtSignal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('playbackControls')
        self.setStyleSheet('''
            QWidget#playbackControls { background: #101b2d; border: 1px solid #385b71; border-radius: 8px; }
            QPushButton { color: #eef5ff; background: #1a3045; border: 1px solid #426478; border-radius: 6px; padding: 5px; font: 16px 'Segoe UI'; }
            QPushButton:hover { background: #285169; }
            QPushButton:pressed { background: #33778a; }
        ''')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(6)
        self.notice = QLabel(parent)
        self.notice.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setStyleSheet("QLabel { color: #ffffff; background: rgba(10,18,30,225); border: 1px solid #64cfc9; border-radius: 7px; padding: 4px; font: 16px 'Segoe UI'; }")
        self.notice.hide()
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice.hide)
        self._queue_revision = 0
        self.search = QPushButton(_icon('search'), '', self)
        self.settings = QPushButton(_icon('settings'), '', self)
        self.queue = QPushButton('Up next (0)', self)
        for button, title in ((self.search,'Search'),(self.settings,'Settings'),(self.queue,'Up next')):
            button.setAccessibleName(title)
            button.setFocusPolicy(Qt.NoFocus)
            button.setAutoRepeat(False)
            layout.addWidget(button)
        for button in (self.search, self.settings):
            button.setFixedWidth(42)
            button.setIconSize(QSize(28,28))
        self.search.setToolTip('Search for a song')
        self.settings.setToolTip('Settings / Setup')
        self.queue.setToolTip('Open the upcoming-song window')
        self.search.clicked.connect(self.search_requested)
        self.settings.clicked.connect(self.settings_requested)
        self.queue.clicked.connect(self._toggle_queue)
        self.panel = _QueueWindow(self.window())
        self.panel.setWindowTitle('Up next — MegaOke')
        self.panel.setModal(False)
        self.panel.setStyleSheet('''
            QDialog { background: transparent; }
            QLabel { color: #7de5e2; font: bold 20px 'Segoe UI'; }
            QPushButton { color: white; background: #254154; padding: 7px 14px; border: none; border-radius: 4px; }
            QListWidget { color: #f0f4fc; selection-color: #ffffff; background: transparent; border: none; font: 18px 'Segoe UI'; }
            QListWidget::item { color: #f0f4fc; padding: 10px 6px; border-bottom: 1px solid #273c50; }
            QListWidget::item:selected { color: #ffffff; background: rgba(46,108,124,150); }
            QPushButton:hover { background: #326074; }
            QPushButton:pressed { background: #407d8c; }
            QPushButton:disabled { color: #a3aebc; background: rgba(25,40,54,140); }
            QPushButton:focus { border: 2px solid #7ce2df; }
        ''')
        panel_layout = QVBoxLayout(self.panel)
        heading = QHBoxLayout()
        heading.addWidget(QLabel('Upcoming songs',self.panel),1)
        close = QPushButton('Close · Esc',self.panel)
        close.clicked.connect(self._close_queue)
        self.panel.rejected.connect(self._on_panel_rejected)
        heading.addWidget(close)
        panel_layout.addLayout(heading)
        self.queue_notice = QLabel(self.panel)
        self.queue_notice.setTextFormat(Qt.PlainText)
        self.queue_notice.setWordWrap(True)
        self.queue_notice.setMaximumHeight(44)
        self.queue_notice.setStyleSheet("color: #ffffff; font: 15px 'Segoe UI'; padding: 4px;")
        self.queue_notice.hide()
        self.notice_timer.timeout.connect(self.queue_notice.hide)
        panel_layout.addWidget(self.queue_notice)
        self.songs = _QueueList(self.panel)
        self.songs.setDragDropMode(QAbstractItemView.InternalMove)
        self.songs.setDefaultDropAction(Qt.MoveAction)
        self.songs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.songs.setDropIndicatorShown(True)
        self.songs.reordered.connect(self._queue_dropped)
        self.songs.delete_requested.connect(self._remove_selected)
        self.panel.delete_requested.connect(self._remove_selected)
        self.songs.currentRowChanged.connect(self._update_queue_actions)
        self.songs.setWordWrap(True)
        palette = self.songs.palette()
        palette.setColor(QPalette.Text, QColor('#f0f4fc'))
        palette.setColor(QPalette.HighlightedText, QColor('#ffffff'))
        self.songs.setPalette(palette)
        panel_layout.addWidget(self.songs, 1)
        edit = QHBoxLayout()
        hint = QLabel('Drag songs to change the order', self.panel)
        hint.setStyleSheet("color: #d5dfee; font: 14px 'Segoe UI';")
        edit.addWidget(hint, 1)
        self.move_up = QPushButton('↑', self.panel)
        self.move_down = QPushButton('↓', self.panel)
        self.move_up.setToolTip('Move selected song up (Alt+Up)')
        self.move_down.setToolTip('Move selected song down (Alt+Down)')
        for button in (self.move_up, self.move_down):
            button.setMinimumSize(38, 36)
            button.setStyleSheet("font: bold 18px 'Segoe UI';")
            edit.addWidget(button)
        self.move_up.setAccessibleName('Move selected song up')
        self.move_down.setAccessibleName('Move selected song down')
        self.move_up.clicked.connect(lambda: self._move_selected(-1))
        self.move_down.clicked.connect(lambda: self._move_selected(1))
        self.move_up.setShortcut('Alt+Up')
        self.move_down.setShortcut('Alt+Down')
        self.remove = QPushButton('Remove selected', self.panel)
        self.remove.setToolTip('Remove only the selected queued song (Delete)')
        self.remove.clicked.connect(self._remove_selected)
        edit.addWidget(self.remove)
        panel_layout.addLayout(edit)
        actions = QHBoxLayout()
        self.pause = QPushButton('Pause', self.panel)
        self.next = QPushButton('Play next (N)', self.panel)
        for button in (self.pause,self.next):
            button.setMinimumHeight(42)
            button.setAutoRepeat(False)
            actions.addWidget(button)
        self.pause.clicked.connect(self.pause_requested)
        self.next.setToolTip('Stop the current song and play the next song')
        self.next.clicked.connect(self._request_next)
        self._next_ready_at = 0.0
        panel_layout.addLayout(actions)
        self.set_playback(False,False)
        self.panel.hide()
        self.set_queue([])

    def mousePressEvent(self, event):
        event.accept()

    def position(self):
        parent = self.parentWidget()
        width = min(260, max(1, parent.width() - 24))
        self.setGeometry(max(0,parent.width()-width-12),12,width,48)
        self.raise_()
        notice_width = min(680, max(1, int(parent.width()*.5)-24))
        # The top gutter sits above Search/Setup; leave the navigation icons free.
        notice_x = max(12, self.x()-notice_width-12)
        self.notice.setGeometry(notice_x, 8, notice_width, 32)
        self.notice.raise_()

    def _close_queue(self):
        if self.receivers(self.queue_closing) > 0:
            self.queue_closing.emit()
        else:
            self.panel.hide()

    def _on_panel_rejected(self):
        if self.receivers(self.queue_closing) > 0:
            self.queue_closing.emit()

    def _toggle_queue(self):
        if self.panel.isVisible():
            self._close_queue()
            return
        self.queue_opening.emit()
        parent = self.parentWidget()
        origin = parent.mapToGlobal(parent.rect().topLeft())
        width = min(680,max(300,parent.width()-32))
        height = min(560,max(180,int(parent.height()*.50)))
        self.panel.resize(width,height)
        self.panel.move(origin.x()+parent.width()-width-16,origin.y()+int(parent.height()*.10))
        self.panel.setWindowOpacity(0.0 if self.receivers(self.queue_opened) > 0 else 1.0)
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        self.queue_opened.emit()

    def set_queue(self,songs,slot_ids=None):
        self._queue_revision += 1
        selected = self.songs.currentItem()
        selected_id = selected.data(Qt.UserRole) if selected else None
        scroll = self.songs.verticalScrollBar().value()
        self.songs.blockSignals(True)
        self.queue.setText(f'Up next ({len(songs)})')
        self.songs.clear()
        if not songs:
            placeholder = QListWidgetItem('No upcoming songs yet. Use Search to add one.')
            placeholder.setFlags(Qt.NoItemFlags)
            self.songs.addItem(placeholder)
        ids = slot_ids if slot_ids is not None else list(range(len(songs)))
        for number,(code,title,artist) in enumerate(songs,1):
            detail = ' · '.join(value for value in (str(code),str(artist or '')) if value)
            item = QListWidgetItem(f'{number}. {title or code}\n{detail}')
            item.setData(Qt.UserRole, ids[number-1])
            font = item.font()
            font.setUnderline(number == 1)
            item.setFont(font)
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
            self.songs.addItem(item)
            if ids[number-1] == selected_id:
                self.songs.setCurrentItem(item)
        self.songs.verticalScrollBar().setValue(scroll)
        self.songs.blockSignals(False)
        self.songs.setDragEnabled(bool(songs))
        self._update_queue_actions()

    def _update_queue_actions(self, *_):
        selected = self.songs.currentItem()
        valid = selected is not None and selected.data(Qt.UserRole) is not None
        self.remove.setEnabled(valid)
        self.move_up.setEnabled(valid and self.songs.currentRow() > 0)
        self.move_down.setEnabled(valid and self.songs.currentRow() < self.songs.count()-1)

    def _move_selected(self, direction):
        row = self.songs.currentRow()
        target = row + direction
        if not 0 <= row < self.songs.count() or not 0 <= target < self.songs.count():
            return
        order = self.songs.slot_order()
        if order[row] is None:
            return
        order[row], order[target] = order[target], order[row]
        self.queue_reordered.emit(order)

    def _remove_selected(self):
        selected = self.songs.currentItem()
        if selected is not None and selected.data(Qt.UserRole) is not None:
            self.remove_requested.emit(selected.data(Qt.UserRole))

    def _queue_dropped(self):
        order, revision = self.songs.slot_order(), self._queue_revision
        # Refreshing the list inside Qt's dropEvent would mutate its model mid-drop.
        QTimer.singleShot(0, lambda: self.queue_reordered.emit(order)
                          if revision == self._queue_revision else None)

    def notify_song_added(self, title, artist='', priority=False):
        prefix = 'Added first to Up next' if priority else 'Added to Up next'
        message = f'{prefix}: {title}' + (f' · {artist}' if artist else '')
        self.notice.setToolTip(message)
        self.notice.setAccessibleName(message)
        self.position()
        self.notice.setText(self.notice.fontMetrics().elidedText(message, Qt.ElideRight, max(1, self.notice.width()-24)))
        if self.panel.isVisible():
            self.queue_notice.setText(self.queue_notice.fontMetrics().elidedText(
                message, Qt.ElideRight, max(1, self.panel.width()-36)))
            self.queue_notice.setToolTip(message)
            self.queue_notice.show()
            self.notice.hide()
        else:
            self.queue_notice.hide()
            self.notice.show()
            self.notice.raise_()
        self.notice_timer.start(4000)

    def set_playback(self, playing, paused, allowed=True, skip_allowed=True, has_queue=False):
        self.pause.setText('Play' if paused else 'Pause')
        pause_enabled = bool(playing and allowed)
        self.pause.setEnabled(pause_enabled)
        can_next = bool((playing or has_queue) and allowed and skip_allowed and time.monotonic() >= self._next_ready_at)
        self.next.setText('Skip (N)' if playing else 'Play next (N)')
        self.next.setEnabled(can_next)
        self.next.setToolTip(
            ('Stop the current song and play the next song' if playing else 'Play the next song in the queue')
            if skip_allowed else
            'Song finishing — Skip is disabled during the final 10 seconds'
        )

    def _request_next(self):
        if time.monotonic() < self._next_ready_at:
            return
        # A click acts immediately; suppress a double-click during transition.
        self._next_ready_at = time.monotonic() + .8
        self.next.setEnabled(False)
        self.next_requested.emit()
