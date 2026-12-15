"""Shared desktop styling: calm dark surfaces, readable text, restrained accents."""
import tkinter as tk
from tkinter import ttk

BG = '#101722'
CARD = '#192331'
TEXT = '#edf3fa'
MUTED = '#9aacc1'
ACCENT = '#67d7c4'
BORDER = '#2b3a4c'


def apply_theme(root):
    root.configure(bg=BG)
    root.option_add('*Font', ('Helvetica', 12))
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', background=BG, foreground=TEXT, fieldbackground=CARD,
                    font=('Helvetica', 12), bordercolor=BORDER)
    style.configure('TFrame', background=BG)
    style.configure('Card.TFrame', background=CARD)
    style.configure('TLabel', background=BG, foreground=TEXT)
    style.configure('Muted.TLabel', foreground=MUTED)
    style.configure('Title.TLabel', font=('Helvetica', 23, 'bold'))
    style.configure('Card.TLabel', background=CARD, foreground=MUTED)
    style.configure('Metric.TLabel', background=CARD, foreground=TEXT, font=('Helvetica', 25, 'bold'))
    style.configure('TButton', padding=(14, 10), background='#26364a', foreground=TEXT,
                    borderwidth=0, focusthickness=2, focuscolor=ACCENT)
    style.map('TButton', background=[('active', '#334b65'), ('disabled', CARD)],
              foreground=[('disabled', '#64768b')])
    style.configure('Primary.TButton', background=ACCENT, foreground='#102923')
    style.map('Primary.TButton', background=[('active', '#8ee9db'), ('disabled', CARD)],
              foreground=[('disabled', '#64768b')])
    style.configure('Danger.TButton', foreground='#ffb7b7', background='#382b38')
    style.map('Danger.TButton', background=[('active', '#553342')])
    style.configure('TEntry', padding=9, fieldbackground=CARD, foreground=TEXT,
                    insertcolor=TEXT, bordercolor=BORDER)
    style.configure('TNotebook', background=BG, borderwidth=0, tabmargins=(0, 0, 0, 14))
    style.configure('TNotebook.Tab', padding=(20, 12), background=BG, foreground=MUTED)
    style.map('TNotebook.Tab', background=[('selected', CARD)], foreground=[('selected', ACCENT)])
    style.configure('Treeview', background=CARD, fieldbackground=CARD, foreground=TEXT,
                    rowheight=36, borderwidth=0, font=('Helvetica', 12))
    style.configure('Treeview.Heading', background='#233145', foreground=MUTED,
                    font=('Helvetica', 11, 'bold'), padding=(10, 12), relief='flat')
    style.map('Treeview', background=[('selected', '#2d5263')], foreground=[('selected', '#ffffff')])
    style.configure('Vertical.TScrollbar', background='#34475e', troughcolor=CARD, borderwidth=0)
    return style


def page_heading(parent, title, subtitle):
    frame = ttk.Frame(parent)
    frame.pack(fill='x', pady=(0, 18))
    ttk.Label(frame, text=title, style='Title.TLabel').pack(anchor='w')
    ttk.Label(frame, text=subtitle, style='Muted.TLabel', wraplength=850).pack(anchor='w', pady=(6, 0))
    return frame


def metric(parent, caption, variable):
    card = ttk.Frame(parent, style='Card.TFrame', padding=(20, 15))
    ttk.Label(card, textvariable=variable, style='Metric.TLabel').pack(anchor='w')
    ttk.Label(card, text=caption, style='Card.TLabel').pack(anchor='w', pady=(4, 0))
    return card


def human_size(size):
    value = float(size)
    for suffix in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or suffix == 'TiB':
            return f'{value:.0f} {suffix}' if suffix == 'B' else f'{value:.1f} {suffix}'
        value /= 1024
