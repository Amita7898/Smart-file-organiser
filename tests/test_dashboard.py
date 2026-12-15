"""Actual Tk dashboard checks with live TCP services and main-thread rendering."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from test_distributed import free_ports, wait_for
from distributed.cluster import Cluster


@unittest.skipUnless(os.environ.get('GUI_TESTS') == '1', 'Set GUI_TESTS=1 with a graphical desktop')
class DashboardTests(unittest.TestCase):
    def test_live_nodes_upload_download_and_main_thread_rendering(self):
        import tkinter as tk
        from tkinter import ttk
        from distributed.desktop import DistributedDesktop
        with tempfile.TemporaryDirectory() as directory:
            cluster = Cluster(Path(directory) / 'cluster', free_ports())
            root = tk.Tk(); root.withdraw()
            dashboard = None
            try:
                cluster.start_all()
                notebook = ttk.Notebook(root); notebook.pack()
                with patch.dict(os.environ, {'SFO_CLIENT_CONFIG': str(cluster.root / 'client.json')}):
                    dashboard = DistributedDesktop(root, notebook)
                self.assertEqual(3, len(notebook.tabs()))
                thread_ids = []
                render = dashboard.render
                def checked(result):
                    thread_ids.append(threading.get_ident()); render(result)
                dashboard.render = checked
                def pump(predicate, timeout=15):
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        root.update()
                        if predicate(): return
                        time.sleep(.02)
                    self.fail('Dashboard did not update')
                dashboard.refresh()
                pump(lambda: len(dashboard.node_tree.get_children()) == 3)
                source = Path(directory) / 'gui-file.txt'; source.write_text('dashboard synthetic content')
                with patch('distributed.desktop.filedialog.askopenfilename', return_value=str(source)):
                    dashboard.upload()
                pump(lambda: len(dashboard.file_tree.get_children()) == 1)
                file_id = dashboard.file_tree.get_children()[0]
                dashboard.file_tree.selection_set(file_id)
                target = Path(directory) / 'download.txt'
                with patch('distributed.desktop.filedialog.asksaveasfilename', return_value=str(target)):
                    dashboard.download()
                pump(target.exists)
                self.assertEqual(source.read_bytes(), target.read_bytes())
                self.assertEqual({threading.get_ident()}, set(thread_ids))
            finally:
                if dashboard:
                    finished = []
                    dashboard.close(lambda: finished.append(True))
                    deadline = time.monotonic() + 10
                    while not finished and time.monotonic() < deadline:
                        root.update(); time.sleep(.02)
                root.destroy(); cluster.close()
