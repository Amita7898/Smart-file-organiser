"""GUI regressions for the visual refresh, path handling, and shutdown."""
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))


@unittest.skipUnless(os.environ.get('GUI_TESTS') == '1', 'Set GUI_TESTS=1 with a graphical desktop')
class GuiAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tkinter
        with patch.object(tkinter.Misc, 'mainloop', return_value=None):
            cls.app = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'src' / 'fileorganiser.py'))
        cls.root = cls.app['root']; cls.root.update()

    @classmethod
    def tearDownClass(cls):
        cls.app['close_app']()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if not cls.root.winfo_exists(): break
                cls.root.update()
            except Exception: break
            time.sleep(.02)

    def test_compound_archive_extension(self):
        self.assertEqual('Archives', self.app['categorize_file']('backup.TAR.GZ'))
        self.assertEqual('Work', self.app['categorize_file']('project.tar.gz'))

    def test_drop_preserves_trailing_filename_spaces(self):
        if not self.app['dnd_available']: self.skipTest('tkinterdnd2 not installed')
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory, patch.object(self.app['messagebox'], 'showinfo'):
            source = Path(directory) / 'synthetic.txt '; source.write_text('unchanged')
            self.app['drop'](SimpleNamespace(data=self.root.tk.call('list', str(source))))
            self.assertTrue((source.parent / 'Others' / source.name).exists())
            self.assertEqual(1, self.app['organizer'].undo())
            self.assertEqual('unchanged', source.read_text())

    def test_four_tabs_and_local_card_bounds(self):
        self.assertEqual(4, len(self.app['notebook'].tabs()))
        self.root.geometry('980x760'); self.root.update()
        for name in ('actions_panel', 'folders_panel', 'canvas', 'select_manual_button', 'view_log_button', 'local_safety'):
            widget = self.app[name]
            self.assertTrue(widget.winfo_ismapped(), name)
            self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), self.root.winfo_rootx() + self.root.winfo_width() + 1, name)
            self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), self.root.winfo_rooty() + self.root.winfo_height() + 1, name)
        self.root.geometry('1180x840'); self.root.update()

    def test_missing_download_configuration_is_reported(self):
        dashboard = self.app['distributed_desktop']
        with patch.object(dashboard, 'selected_file', return_value={'id': 'x', 'name': 'sample.txt'}), \
             patch('distributed.desktop.filedialog.asksaveasfilename', return_value='/tmp/not-created-audit'), \
             patch.object(dashboard, 'client', side_effect=FileNotFoundError('Missing config')), \
             patch('distributed.desktop.messagebox.showerror') as error:
            dashboard.download()
            error.assert_called_once()

    def test_stale_cluster_response_is_discarded(self):
        dashboard = self.app['distributed_desktop']; callbacks = []
        old = dashboard.config_path.get()
        def capture(label, function, callback, quiet=False): callbacks.append(callback); return True
        try:
            with patch.object(dashboard, 'client'), patch.object(dashboard, 'submit', side_effect=capture), patch.object(dashboard, 'render') as render:
                dashboard.refreshing = False; dashboard.refresh()
                dashboard.config_path.set('/nonexistent/another-cluster.json')
                dashboard.refreshing = False; callbacks[0](([], {}, {}))
                render.assert_not_called()
        finally:
            dashboard.config_path.set(old); dashboard.refreshing = False

    def test_failed_render_does_not_stop_event_pump(self):
        dashboard = self.app['distributed_desktop']
        def broken(_): raise ValueError('synthetic render failure')
        completed = []
        dashboard.events.put((True, 'Synthetic', None, broken, True))
        dashboard.events.put((True, 'Synthetic', None, lambda _: completed.append(True), True))
        dashboard.drain()
        self.assertEqual([True], completed)
