"""Guard against accidental class-method overrides and verify CLI GUI dispatch."""
import ast
import pathlib
import threading
import unittest
from unittest.mock import Mock, patch
from PyQt5.QtCore import QThread
from PyQt5.QtWidgets import QApplication, QWidget
from PyQt5.QtTest import QTest
from megaoke.services import cli_args


class TestSourceIntegrity(unittest.TestCase):
    def test_no_accidental_duplicate_class_methods(self):
        failures = []
        for path in pathlib.Path('megaoke').rglob('*.py'):
            if path.name == 'resources_rc.py':
                continue
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
                seen = set()
                for node in cls.body:
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    accessor = any(isinstance(d, ast.Attribute) and d.attr in ('setter', 'deleter')
                                   for d in node.decorator_list)
                    if node.name in seen and not accessor:
                        failures.append(f'{path}:{node.lineno} {cls.name}.{node.name}')
                    seen.add(node.name)
        self.assertEqual(failures, [])

    def test_cli_exit_closes_without_applying_other_commands(self):
        window = Mock()
        cli_args.apply_args_to_window(window, {'kill': True, 'playsong': '12345'})
        window.close.assert_called_once_with()
        window.play_song_by_code.assert_not_called()

    def test_ipc_command_is_delivered_on_gui_thread(self):
        app = QApplication.instance() or QApplication([])
        window = QWidget()
        window._closing = False
        calls = []
        window.close = lambda: calls.append(QThread.currentThread())
        with patch.object(cli_args, 'IPC_PORT', 0):
            cli_args.start_ipc_server(window)
            try:
                sender = threading.Thread(target=lambda: cli_args._dispatch_ipc_on_main_thread(window, {'kill': True}))
                sender.start()
                sender.join(1)
                for _ in range(50):
                    app.processEvents()
                    if calls:
                        break
                    QTest.qWait(10)
                self.assertEqual(calls, [app.thread()])
                window._closing = True
                cli_args._dispatch_ipc_on_main_thread(window, {'kill': True})
                app.processEvents()
                self.assertEqual(len(calls), 1)
            finally:
                window._ipc_running = False
                window._ipc_thread.join(2)
                self.assertFalse(window._ipc_thread.is_alive())
