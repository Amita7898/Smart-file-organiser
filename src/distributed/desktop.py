"""Tk views for real distributed services. All widget access stays on Tk's thread."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import uuid
from .client import Client
from .cluster import Cluster
from desktop_theme import page_heading, metric, human_size, CARD, MUTED, ACCENT


class DistributedDesktop:
    def __init__(self, root, notebook):
        self.root = root
        self.events = Queue()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='desktop-network')
        self.slots = threading.BoundedSemaphore(8)
        self.closed = False
        self.timers = set()
        self.refreshing = False
        self.last_event = 0
        self.cluster = None
        self.manager_lock = threading.Lock()
        self.files = {}
        self.config_path_generation = 0
        default = Path.home() / '.smart-file-organizer' / 'demo' / 'client.json'
        self.config_path = tk.StringVar(value=os.environ.get('SFO_CLIENT_CONFIG', str(default)))
        self.config_path.trace_add('write', self.connection_changed)
        self.file_count = tk.StringVar(value='—')
        self.total_size = tk.StringVar(value='—')
        self.protection = tk.StringVar(value='Not connected')
        self.status = tk.StringVar(value='Local organizer is ready. Connect to a cluster or start the local demo.')
        files_tab = ttk.Frame(notebook, padding=12)
        nodes_tab = ttk.Frame(notebook, padding=12)
        operations_tab = ttk.Frame(notebook, padding=12)
        for tab, name in ((files_tab, 'Distributed Files'), (nodes_tab, 'Storage Nodes'), (operations_tab, 'Operations')):
            notebook.add(tab, text=name)
        page_heading(files_tab, 'Your files, beyond one device.', 'Upload a copy. Verify every byte. Recover from a healthy replica when a node goes offline.')
        summaries = ttk.Frame(files_tab); summaries.pack(fill='x', pady=(0, 18))
        for index, (caption, variable) in enumerate((('STORED FILES', self.file_count), ('LOGICAL STORAGE', self.total_size), ('REPLICA HEALTH', self.protection))):
            summaries.columnconfigure(index, weight=1, uniform='summary')
            metric(summaries, caption, variable).grid(row=0, column=index, sticky='ew', padx=(0, 12 if index < 2 else 0))
        page_heading(nodes_tab, 'A clear view of your cluster.', 'Independent storage processes. Live health, storage usage, and placement membership.')
        page_heading(operations_tab, 'Every operation, accounted for.', 'Follow transfers, replica repairs, failures, and recovery as they happen.')
        connection = ttk.Frame(files_tab); connection.pack(fill='x')
        ttk.Label(connection, text='Client config:').pack(side='left')
        ttk.Entry(connection, textvariable=self.config_path).pack(side='left', fill='x', expand=True, padx=8)
        ttk.Button(connection, text='Browse', command=self.browse).pack(side='left')
        ttk.Button(connection, text='Connect / Refresh', command=self.refresh).pack(side='left', padx=5)
        self.file_tree = self.tree(files_tab, ('name', 'size', 'state', 'replicas', 'nodes'),
                                   ('Filename', 'Size', 'State', 'Available / Desired', 'Replica nodes'))
        buttons = ttk.Frame(files_tab); buttons.pack(fill='x', pady=10)
        ttk.Button(buttons, text='Upload copy…', command=self.upload, style='Primary.TButton').pack(side='left')
        ttk.Button(buttons, text='Download selected…', command=self.download).pack(side='left', padx=8)
        ttk.Button(buttons, text='Inspect selected', command=self.inspect).pack(side='left')
        ttk.Label(files_tab, textvariable=self.status, wraplength=850).pack(fill='x')
        ttk.Label(files_tab, text='Uploads keep originals. Replication is not a backup.', foreground='#f3ca7c').pack(anchor='w', pady=8)
        self.node_tree = self.tree(nodes_tab, ('id', 'address', 'health', 'used', 'free', 'membership'),
                                   ('Node', 'Address', 'Health', 'Stored', 'Free on disk', 'Placement'))
        controls = ttk.Frame(nodes_tab); controls.pack(fill='x', pady=10)
        actions = [('Start local demo', self.start_demo), ('Start selected', self.start_node),
                   ('Stop selected', self.stop_node), ('Add local node4', self.add_fourth),
                   ('Add LAN node…', self.add_remote), ('Remove from placement', self.remove_node)]
        for index, (label, callback) in enumerate(actions):
            column = index % 3
            controls.columnconfigure(column, weight=1, uniform='controls')
            ttk.Button(controls, text=label, command=callback,
                       style='Primary.TButton' if index == 0 else 'TButton').grid(row=index // 3, column=column, sticky='ew', padx=(0, 8), pady=4)
        ttk.Label(nodes_tab, text='Start/Stop controls manage only processes launched by this desktop. LAN nodes run on their own hosts.', wraplength=850).pack(anchor='w')
        log_frame = ttk.Frame(operations_tab); log_frame.pack(fill='both', expand=True)
        self.log = tk.Text(log_frame, bg=CARD, fg='#d7e4f2', state='disabled', wrap='word',
                           font=('Menlo', 11), padx=18, pady=16, relief='flat', borderwidth=0)
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side='left', fill='both', expand=True); scroll.pack(side='right', fill='y')
        self.log.tag_configure('failure', foreground='#ffb1b5')
        self.log.tag_configure('recovery', foreground=ACCENT)
        self.log.tag_configure('normal', foreground='#d7e4f2')
        self.schedule(100, self.drain)
        self.schedule(2000, self.poll)

    def schedule(self, delay, callback):
        def run():
            self.timers.discard(timer)
            if not self.closed: callback()
        timer = self.root.after(delay, run)
        self.timers.add(timer)

    def connection_changed(self, *_):
        self.config_path_generation += 1
        self.last_event = 0

    def safe_client(self):
        try:
            return self.client()
        except Exception as exc:
            self.status.set('Configuration error: ' + str(exc))
            messagebox.showerror('Configuration', str(exc))
            return None

    def tree(self, parent, columns, headings):
        frame = ttk.Frame(parent); frame.pack(fill='both', expand=True, pady=10)
        tree = ttk.Treeview(frame, columns=columns, show='headings', selectmode='browse')
        for col, heading in zip(columns, headings):
            tree.heading(col, text=heading); tree.column(col, width=125, minwidth=70)
        tree.column(columns[0], width=200, minwidth=130)
        tree.tag_configure('healthy', foreground='#83dec1')
        tree.tag_configure('warning', foreground='#efc77d')
        tree.tag_configure('offline', foreground='#ef9aa5')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side='left', fill='both', expand=True); scroll.pack(side='right', fill='y')
        return tree

    def append(self, text):
        tag = 'failure' if any(word in text.lower() for word in ('fail', 'corrupt', 'unavailable')) else 'recovery' if any(word in text.lower() for word in ('recover', 'verified', 'committed')) else 'normal'
        self.log.configure(state='normal'); self.log.insert('end', text + '\n', tag)
        if int(self.log.index('end-1c').split('.')[0]) > 2000:
            self.log.delete('1.0', '500.0')
        self.log.see('end'); self.log.configure(state='disabled')

    def client(self):
        # Called on the UI thread; workers receive immutable configuration snapshots.
        return Client(json.loads(Path(self.config_path.get()).expanduser().read_text()))

    def submit(self, label, function, callback=None, quiet=False):
        if self.closed: return
        if not self.slots.acquire(blocking=False):
            self.status.set('Operation queue is full; wait for an active operation to finish.')
            return
        if not quiet: self.append(label)
        def work():
            try: self.events.put((True, label, function(), callback, quiet))
            except Exception as exc: self.events.put((False, label, str(exc), callback, quiet))
            finally: self.slots.release()
        self.pool.submit(work)
        return True

    def drain(self):
        if self.closed: return
        try:
            for _ in range(50):
                ok, label, result, callback, quiet = self.events.get_nowait()
                if label == 'Refresh': self.refreshing = False
                if ok:
                    if callback:
                        try: callback(result)
                        except Exception as exc:
                            self.status.set('Display error: ' + str(exc))
                            self.append('Display callback failed: ' + str(exc))
                    if not quiet: self.append(label + ': finished')
                else:
                    self.status.set(label + ': ' + result)
                    if not quiet: self.append(label + ': FAILED — ' + result)
        except Empty: pass
        self.schedule(100, self.drain)

    def browse(self):
        path = filedialog.askopenfilename(title='Select client JSON configuration', filetypes=[('JSON', '*.json')])
        if path:
            self.config_path.set(path); self.last_event = 0; self.refresh()

    def refresh(self):
        if self.refreshing or self.closed: return
        try: client = self.client()
        except Exception as exc:
            self.status.set('Choose a client config or start the local demo. ' + str(exc)); return
        after = self.last_event
        generation = self.config_path_generation
        def fetch():
            files, offset = [], 0
            while offset is not None:
                page = client.call('LIST_FILES', offset=offset)
                files.extend(page['files']); offset = page['next_offset']
            return files, client.call('CLUSTER_STATUS'), client.call('EVENTS', after=after)
        self.refreshing = True
        def render_if_current(result):
            if generation == self.config_path_generation:
                self.render(result)
            else:
                self.refresh()
        if not self.submit('Refresh', fetch, render_if_current, quiet=True): self.refreshing = False

    def render(self, result):
        files, status, events = result
        self.file_count.set(str(len(files)))
        self.total_size.set(human_size(sum(file['size'] for file in files)))
        degraded = sum(file['available_replicas'] < file['replicas'] for file in files)
        self.protection.set(f'{degraded} need attention' if degraded else 'All protected' if files else 'Ready')
        selected = self.file_tree.selection()
        self.file_tree.delete(*self.file_tree.get_children())
        self.files = {file['id']: file for file in files}
        for file in files:
            self.file_tree.insert('', 'end', iid=file['id'], tags=('warning' if file['available_replicas'] < file['replicas'] else 'healthy',), values=(file['name'], human_size(file['size']), file['state'],
                                  f"{file['available_replicas']} / {file['replicas']}", ', '.join(r['node_id'] for r in file['locations'])))
        if selected and selected[0] in self.files: self.file_tree.selection_set(selected[0])
        selected_nodes = self.node_tree.selection()
        self.node_tree.delete(*self.node_tree.get_children())
        for node in status['nodes']:
            endpoint = node['endpoint']
            self.node_tree.insert('', 'end', iid=node['id'], tags=('healthy' if node['health'] == 'healthy' else 'offline' if node['health'] == 'unavailable' else 'warning',), values=(node['id'], f"{endpoint['host']}:{endpoint['port']}", node['health'], human_size(node['used_bytes']), human_size(node['free_bytes']), 'active' if node['active'] else 'removed'))
        if selected_nodes and self.node_tree.exists(selected_nodes[0]): self.node_tree.selection_set(selected_nodes[0])
        for event in events['events']:
            self.append(f"#{event['id']} {event['kind']} {event['file_id'] or ''} {event['node_id'] or ''}: {event['detail']}")
            self.last_event = event['id']
        self.status.set(f"Connected • {len(files)} files • target replication {status['replication']} • refreshed from live services")

    def poll(self):
        if self.closed: return
        if Path(self.config_path.get()).expanduser().exists(): self.refresh()
        self.schedule(2000, self.poll)

    def upload(self):
        path = filedialog.askopenfilename(title='Upload a copy to distributed storage')
        if not path: return
        try: client = self.client()
        except Exception as exc: messagebox.showerror('Configuration', str(exc)); return
        operation = str(uuid.uuid4())
        def done(result):
            self.status.set(f"Upload {result['file']['state']} • operation {operation}")
            self.append(json.dumps(result['file'], ensure_ascii=False)); self.refresh()
        self.submit(f'Upload {Path(path).name} • operation {operation}', lambda: client.upload(path, operation), done)

    def selected_file(self):
        selection = self.file_tree.selection()
        if not selection: return None
        return self.files[selection[0]]

    def download(self):
        file = self.selected_file()
        if not file: return
        destination = filedialog.asksaveasfilename(title='Download to a NEW filename', initialfile=file['name'])
        if not destination: return
        client = self.safe_client()
        if client is None: return
        self.submit('Download ' + file['name'], lambda: client.download(file['id'], destination), lambda _: self.status.set('Download verified and saved'))

    def inspect(self):
        file = self.selected_file()
        if file: messagebox.showinfo('Stored file metadata', json.dumps(file, indent=2, ensure_ascii=False))

    def start_demo(self):
        directory = Path.home() / '.smart-file-organizer' / 'demo'
        def start():
            with self.manager_lock:
                if self.cluster is None: self.cluster = Cluster(directory)
                self.cluster.start_all()
            return str(self.cluster.root / 'client.json')
        def done(path): self.config_path.set(path); self.refresh()
        self.submit('Start local cluster', start, done)

    def local_selected(self):
        selection = self.node_tree.selection()
        if not self.cluster:
            messagebox.showinfo('Local process control', 'Start the demo from this desktop to manage its child processes.')
            return None
        return selection[0] if selection else None

    def start_node(self):
        node = self.local_selected()
        if node: self.submit('Start ' + node, lambda: self.cluster.start(node), lambda _: self.refresh())

    def stop_node(self):
        node = self.local_selected()
        if node: self.submit('Stop ' + node, lambda: self.cluster.stop(node), lambda _: self.refresh())

    def add_fourth(self):
        if not self.cluster:
            messagebox.showinfo('Demo', 'Start the local demo first.'); return
        client = self.safe_client()
        if client is None: return
        def add():
            self.cluster.start('node4')
            config = json.loads((self.cluster.root / 'node4.json').read_text())
            client.call('ADD_NODE', node={k: config[k] for k in ('id', 'host', 'port')})
        self.submit('Add node4 and rebalance', add, lambda _: self.refresh())

    def add_remote(self):
        value = simpledialog.askstring('Add storage node', 'Node ID, hostname, port (comma separated). Configure TLS on the coordinator first.')
        if not value: return
        try:
            node_id, host, port = [v.strip() for v in value.split(',')]
            node = {'id': node_id, 'host': host, 'port': int(port)}
            ca = simpledialog.askstring('TLS CA', 'CA certificate path on the COORDINATOR host (required for LAN):')
            if ca: node['ca'] = ca
            client = self.client()
        except Exception as exc: messagebox.showerror('Invalid node', str(exc)); return
        self.submit('Register ' + node_id, lambda: client.call('ADD_NODE', node=node), lambda _: self.refresh())

    def remove_node(self):
        selection = self.node_tree.selection()
        if not selection: return
        node = selection[0]; client = self.safe_client()
        if client is None: return
        self.submit('Remove ' + node + ' from placement', lambda: client.call('REMOVE_NODE', node_id=node), lambda _: self.refresh())

    def close(self, done):
        if self.closed: return
        self.closed = True
        for timer in self.timers:
            self.root.after_cancel(timer)
        self.timers.clear()
        def finish():
            self.pool.shutdown(wait=True, cancel_futures=True)
            if self.cluster: self.cluster.close()
            self.events.put(('closed',))
        threading.Thread(target=finish, daemon=True).start()
        def check():
            try:
                while True:
                    item = self.events.get_nowait()
                    if item == ('closed',): done(); return
            except Empty: pass
            self.root.after(100, check)
        check()
