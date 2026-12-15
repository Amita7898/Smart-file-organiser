# Frozen desktop bundles also launch their own node/coordinator child processes.
import sys
if __name__ == '__main__' and len(sys.argv) > 2 and sys.argv[1] == '--distributed-service':
    service = sys.argv[2]
    sys.argv = [sys.argv[0], *sys.argv[3:]]
    if service == 'node':
        from distributed.node import main
    elif service == 'coordinator':
        from distributed.coordinator import main
    else:
        raise SystemExit('Unknown distributed service')
    main()
    raise SystemExit(0)

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue, Empty
from organizer_core import Organizer
from tkinter import *
from tkinter import filedialog, messagebox, scrolledtext, ttk

# All move paths share the same native no-replace and undo implementation.
organizer = Organizer()
ui_events = Queue()

# ---------------- GUI Root ----------------
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    root = TkinterDnD.Tk()
    dnd_available = True
except ImportError:
    root = Tk()
    dnd_available = False
    print("Drag & drop not available. Install tkinterdnd2 for drag & drop support.")

root.title("Smart File Organizer 2.0")
root.geometry("1180x840")
root.minsize(980, 760)
root.resizable(True, True)
from desktop_theme import apply_theme, BG, CARD, TEXT, MUTED, ACCENT
style = apply_theme(root)
brand = Frame(root, bg=BG)
brand.pack(fill=X, padx=28, pady=(22, 16))
Label(brand, text="SMART FILE ORGANIZER", font=("Helvetica", 13, "bold"), bg=BG, fg=TEXT).pack(side=LEFT)
Label(brand, text="2.0", font=("Helvetica", 10, "bold"), bg="#24473f", fg=ACCENT, padx=10, pady=4).pack(side=LEFT, padx=12)
Label(brand, text="YOUR FILES. ORGANIZED & CONNECTED.", font=("Helvetica", 10), bg=BG, fg=MUTED).pack(side=RIGHT)
notebook = ttk.Notebook(root)
notebook.pack(fill=BOTH, expand=True, padx=24, pady=(0, 22))
local_tab = Frame(notebook, bg=BG, padx=16, pady=12)
notebook.add(local_tab, text='Local File Organizer')
from desktop_theme import page_heading
page_heading(local_tab, 'A little order. A lot more space.',
             'Organize files on this computer. Your local tools work even when the storage cluster is offline.')
local_body = Frame(local_tab, bg=BG)
local_body.pack(fill=BOTH, expand=True, pady=(10, 20))
actions_panel = Frame(local_body, bg=CARD, padx=24, pady=24)
actions_panel.pack(side=LEFT, fill=Y, padx=(0, 18))
folders_panel = Frame(local_body, bg=CARD, padx=20, pady=24)
folders_panel.pack(side=LEFT, fill=BOTH, expand=True)

from distributed.desktop import DistributedDesktop
distributed_desktop = DistributedDesktop(root, notebook)


# ---------------- Progress Bar ----------------
progress_frame = Frame(local_tab, bg="#101722")
progress_frame.pack(fill=X, pady=(0, 8))

canvas = Canvas(progress_frame, width=700, height=8, bg="#233145", bd=0, highlightthickness=0, relief='ridge')
canvas.pack(fill=X)
progress_rect = canvas.create_rectangle(0, 0, 0, 8, fill="#67d7c4", width=0)
progress_label = Label(progress_frame, text="0%", font=("Arial", 11, "bold"), bg="#101722", fg="#fff")
progress_label.pack(pady=5)

# ---------------- Logging ----------------
session_log = []
def log_action(action):
    # Move logs stay in this process; never write personal paths to the source tree.
    session_log.append(action)

# ---------------- Automatic Categorization ----------------
file_categories = {
    "Documents": [".pdf", ".docx", ".txt", ".pptx", ".xlsx"],
    "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp"],
    "Videos": [".mp4", ".mkv", ".avi", ".mov"],
    "Music": [".mp3", ".wav", ".flac"],
    "Archives": [".zip", ".rar", ".7z", ".tar.gz"],
}

name_keywords = {
    "Work": ["report", "project", "assignment"],
    "Personal": ["photo", "selfie", "diary"],
}

def categorize_file(filename):
    lname = filename.lower()
    for category, keywords in name_keywords.items():
        if any(kw in lname for kw in keywords):
            return category
    ext = '.tar.gz' if lname.endswith('.tar.gz') else os.path.splitext(filename)[1].lower()
    for category, exts in file_categories.items():
        if ext in exts:
            return category
    return "Others"

# ---------------- Smooth Progress Update ----------------
def update_progress_smooth(target):
    # Called only on Tk's thread; avoid sleeping inside UI callbacks.
    width = int(max(1, canvas.winfo_width()) * max(0, min(100, target)) / 100)
    canvas.coords(progress_rect, 0, 0, width, 8)
    progress_label.config(text=f"{target}%")

# ---------------- Manual Mode ----------------
def manual_mode():
    file_path = filedialog.askopenfilename(title="Select File to Organize")
    if not file_path:
        return
    try:
        folder = os.path.dirname(file_path)
        filename = os.path.basename(file_path)
        category = categorize_file(filename)
        status = organizer.move(file_path, category)
        if status == 0:
            messagebox.showinfo("Skipped", "A destination with that name already exists. Both files were kept.")
            return
        if status < 0:
            raise OSError("Move failed. Check permissions and the category directory.")
        log_action(f"Manual: {filename} -> {category}")
        update_progress_smooth(100)
        update_progress_smooth(0)
        messagebox.showinfo("Success", f"{filename} moved to {category}!")
    except Exception as e:
        messagebox.showerror("Error", str(e))

# ---------------- Auto Mode ----------------
watching_folders = []
auto_running = False
folder_status_labels = {}  # folder -> Label

folders_frame = Frame(folders_panel, bg=CARD)
folders_frame.pack(pady=5, fill=X)
Label(folders_frame, text="WATCHED FOLDERS", bg=CARD, fg=MUTED, font=("Helvetica", 10, "bold")).pack(anchor=W)
Label(folders_frame, text="Add a folder to keep incoming files organized.", bg=CARD, fg=TEXT, wraplength=400, justify=LEFT).pack(anchor=W, pady=(10, 20))
folders_list_frame = Frame(folders_frame, bg=CARD)
folders_list_frame.pack(padx=10, fill=X)

# ---------------- Folder Management ----------------
def refresh_watched_folders():
    for widget in folders_list_frame.winfo_children():
        widget.destroy()
    folder_status_labels.clear()
    if not watching_folders:
        Label(folders_list_frame, text="No folders watched yet\n\nChoose Add watched folder to get started.", bg=CARD, fg=MUTED, justify=LEFT, pady=30).pack(anchor=W)
    for folder in tuple(watching_folders):
        folder_frame = Frame(folders_list_frame, bg="#192331")
        folder_frame.pack(fill=X, pady=2)
        folder_label = Label(folder_frame, text=Path(folder).name, bg="#192331", fg="#fff", anchor=W)
        folder_label.pack(side=LEFT, padx=5, expand=True, fill=X)
        status_label = Label(folder_frame, text="Idle", bg="#192331", fg="green", width=15)
        status_label.pack(side=LEFT, padx=5)
        folder_status_labels[folder] = status_label
        btn = Button(folder_frame, text="Remove", bg="#f44336", fg="#222", relief=FLAT, bd=0,
                     activebackground="#555", activeforeground="#fff",
                     command=lambda f=folder: remove_folder(f))
        btn.pack(side=RIGHT, padx=5)

def remove_folder(folder):
    if folder in watching_folders:
        watching_folders.remove(folder)
        folder_status_labels.pop(folder, None)
        refresh_watched_folders()
        log_action(f"Stopped watching folder: {folder}")
        if not watching_folders:
            stop_auto_mode()

# ---------------- Auto Mode Functions ----------------
def scan_new_files(folder):
    try:
        moved = organizer.scan(folder, lambda value: ui_events.put(("progress", value)))
        if moved < 0:
            ui_events.put(("error", "Automatic scan could not open the folder."))
        else:
            ui_events.put(("scanned", folder, moved))
    except Exception:
        ui_events.put(("error", "Automatic scan failed; files were left in place."))

def auto_mode():
    global auto_running, watch_thread
    folder = filedialog.askdirectory(title="Select Folder to Organize")
    if not folder:
        return
    if folder not in watching_folders:
        watching_folders.append(folder)
        refresh_watched_folders()
        messagebox.showinfo("Folder Added", f"Folder added for auto organization:\n{folder}")
    if not auto_running and (watch_thread is None or not watch_thread.is_alive()):
        auto_running = True
        stop_event.clear()
        stop_auto_btn.pack(pady=5)
        watch_thread = threading.Thread(target=run_auto_watch, daemon=True)
        watch_thread.start()

stop_event = threading.Event()
watch_thread = None

def run_auto_watch():
    while not stop_event.is_set():
        for folder in tuple(watching_folders):
            if stop_event.is_set():
                break
            scan_new_files(folder)
        stop_event.wait(2)
    ui_events.put(("stopped",))

def stop_auto_mode():
    global auto_running, watching_folders
    stop_event.set()
    auto_running = False
    watching_folders.clear()
    folder_status_labels.clear()
    refresh_watched_folders()
    update_progress_smooth(0)
    progress_label.config(text="Auto Mode Stopped")
    stop_auto_btn.pack_forget()
    select_auto_button.config(state=DISABLED)
    def confirm_stopped():
        if watch_thread is not None and watch_thread.is_alive():
            root.after(50, confirm_stopped)
        else:
            select_auto_button.config(state=NORMAL)
            messagebox.showinfo("Stopped", "Auto Mode has been stopped.")
    confirm_stopped()

# ---------------- Undo ----------------
def undo_move():
    try:
        status = organizer.undo()
        if status == 1:
            log_action("Undo succeeded")
            messagebox.showinfo("Undo", "Last successful move restored.")
        elif status == 0:
            messagebox.showinfo("Undo", "Nothing restored: no move is available, or the original path is occupied.")
        else:
            messagebox.showerror("Undo", "Nothing restored: the moved file changed or the move could not be reversed.")
        update_progress_smooth(0)
    except Exception as e:
        messagebox.showerror("Error", str(e))

# ---------------- View Log ----------------
def view_log():
    if not session_log:
        messagebox.showinfo("Log", "No log file found.")
        return
    log_window = Toplevel(root)
    log_window.title("Organizer Log")
    log_window.geometry("650x400")
    log_window.configure(bg="#192331")
    txt = scrolledtext.ScrolledText(log_window, wrap=WORD, bg="#1e1e2e", fg="#f0f0f0", insertbackground="white")
    txt.pack(expand=True, fill=BOTH)
    txt.insert(END, "\n".join(session_log))
    txt.config(state=DISABLED)

# ---------------- Drag & Drop ----------------
def drop(event):
    if not dnd_available:
        return
    try:
        paths = root.tk.splitlist(event.data)
    except TclError:
        return
    for path in paths:
        if os.path.isfile(path):
            folder = os.path.dirname(path)
            filename = os.path.basename(path)
            category = categorize_file(filename)
            status = organizer.move(path, category)
            if status == 1:
                log_action(f"DnD: {filename} -> {category}")
            else:
                messagebox.showinfo("Not moved", "Destination exists or the move failed. Existing files were kept.")
        elif os.path.isdir(path):
            if path not in watching_folders:
                watching_folders.append(path)
                refresh_watched_folders()
                messagebox.showinfo("Folder Added", f"Folder added for auto organization:\n{path}")

# ---------------- Local action card ----------------
Label(actions_panel, text="LOCAL WORKSPACE", font=("Helvetica", 10, "bold"), bg=CARD, fg=MUTED).pack(anchor=W)
Label(actions_panel, text="Everything in its place", font=("Helvetica", 18, "bold"), bg=CARD, fg=TEXT).pack(anchor=W, pady=(12, 8))
Label(actions_panel, text="Sort a file, watch a folder, or drop files\nanywhere in this window.", font=("Helvetica", 12), bg=CARD, fg=MUTED, justify=LEFT).pack(anchor=W, pady=(0, 24))
button_frame = Frame(actions_panel, bg=CARD)
button_frame.pack(fill=X)

def create_button(text, command, bg):
    return ttk.Button(button_frame, text=text, command=command, width=29,
                      style='Primary.TButton' if bg == 'primary' else 'Danger.TButton' if bg == 'danger' else 'TButton')

select_manual_button = create_button("Organize a file…", manual_mode, 'primary')
select_manual_button.pack(fill=X, pady=5)
select_auto_button = create_button("Add watched folder…", auto_mode, '')
select_auto_button.pack(fill=X, pady=5)
undo_button = create_button("Undo last move", undo_move, '')
undo_button.pack(fill=X, pady=5)
view_log_button = create_button("View local activity", view_log, '')
view_log_button.pack(fill=X, pady=5)
stop_auto_btn = create_button("Stop watching", stop_auto_mode, 'danger')
Label(actions_panel, text="SAFE BY DEFAULT\nExisting files are never replaced.\nSuccessful moves can be undone this session.", font=("Helvetica", 11), bg=CARD, fg=MUTED, justify=LEFT).pack(anchor=W, pady=(30, 0))
refresh_watched_folders()

# Enable Drag & Drop if available
if dnd_available:
    root.drop_target_register(DND_FILES)
    root.dnd_bind('<<Drop>>', drop)

def process_events():
    try:
        for _ in range(100):
            event = ui_events.get_nowait()
            if event[0] == "progress":
                update_progress_smooth(event[1])
            elif event[0] == "scanned":
                folder, moved = event[1:]
                if folder in folder_status_labels:
                    folder_status_labels[folder].config(text=f"Moved: {max(0, moved)}", fg="gray")
                log_action(f"Auto scan: {max(0, moved)} moved; collisions kept")
            elif event[0] == "error":
                log_action(event[1])
    except Empty:
        pass
    root.after(100, process_events)

def close_app():
    if distributed_desktop.closed:
        return
    stop_event.set()
    for timer in root.tk.call('after', 'info'):
        root.after_cancel(timer)
    def finish_local():
        if watch_thread is not None and watch_thread.is_alive():
            root.after(50, finish_local)
        else:
            root.destroy()
    distributed_desktop.close(finish_local)

root.protocol("WM_DELETE_WINDOW", close_app)
root.after(100, process_events)
root.mainloop()
