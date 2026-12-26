import hashlib
import os
import re
import sqlite3
import tempfile
import tkinter as tk
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from tkinter import ttk

import pymupdf


PROCESS_NUMBER = re.compile(r'\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}')


@dataclass(frozen=True)
class LibraryEntry:
    key: str
    title: str
    pages: int
    position: int

    @property
    def case_number(self):
        match = PROCESS_NUMBER.search(self.title)
        return match.group() if match else ''


class LocalLibrary:
    def __init__(self, folder):
        self.folder = folder
        self.documents = folder / 'PDFs'
        self.documents.mkdir(parents=True, exist_ok=True)
        self.database = folder / 'biblioteca.sqlite3'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS documents ('
                'key TEXT PRIMARY KEY, title TEXT NOT NULL, pages INTEGER NOT NULL, '
                'position INTEGER NOT NULL DEFAULT 0, opened INTEGER NOT NULL)'
            )

    def pdf(self, key):
        return self.documents / f'{key}.pdf'

    def thumbnail(self, key):
        return self.documents / f'{key}.png'

    def entries(self):
        with closing(sqlite3.connect(self.database)) as db:
            return [LibraryEntry(*row) for row in db.execute(
                'SELECT key, title, pages, position FROM documents ORDER BY opened DESC'
            )]

    def position(self, key):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute('SELECT position FROM documents WHERE key = ?', (key,)).fetchone()
            return row[0]

    def mark_opened(self, key):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE documents SET opened = ? WHERE key = ?', (time_ns(), key))

    def save_position(self, key, page):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE documents SET position = ? WHERE key = ?', (page, key))

    def import_pdf(self, source):
        source = Path(source)
        digest = hashlib.sha256()
        staged = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.documents, suffix='.pdf', delete=False) as copy:
                staged = Path(copy.name)
                with source.open('rb') as original:
                    for chunk in iter(lambda: original.read(1024 * 1024), b''):
                        digest.update(chunk)
                        copy.write(chunk)
            key = digest.hexdigest()
            with closing(sqlite3.connect(self.database)) as db, db:
                row = db.execute('SELECT key, title, pages, position FROM documents WHERE key = ?',
                                 (key,)).fetchone()
            if row and self.pdf(key).is_file():
                return LibraryEntry(*row)
            with pymupdf.open(staged) as pdf:
                if not pdf.is_pdf or pdf.needs_pass or not len(pdf):
                    raise ValueError('Selecione um PDF com páginas e sem senha.')
                pages = len(pdf)
                first = pdf[0]
                scale = min(172 / first.rect.width, 158 / first.rect.height)
                thumbnail = first.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            # Publish the entire file before adding its database entry.
            if not self.pdf(key).is_file():
                os.replace(staged, self.pdf(key))
            thumbnail.save(self.thumbnail(key))
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute(
                    'INSERT OR IGNORE INTO documents (key, title, pages, opened) VALUES (?, ?, ?, ?)',
                    (key, source.stem, pages, time_ns()),
                )
                row = db.execute('SELECT key, title, pages, position FROM documents WHERE key = ?',
                                 (key,)).fetchone()
            return LibraryEntry(*row)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


class LibraryHome(ttk.Frame):
    def __init__(self, root, open_entry, import_pdf):
        super().__init__(root, padding=24)
        self.open_entry = open_entry
        self.entries = []
        self.tiles = []
        self.columns = 0

        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 15))
        ttk.Label(toolbar, text='Biblioteca de processos',
                  font=('Segoe UI', 19, 'bold')).pack(side='left')
        ttk.Button(toolbar, text='Importar PDF', command=import_pdf).pack(side='right')
        self.feedback = ttk.Label(self)
        self.feedback.pack(anchor='w', pady=(0, 9))

        view = ttk.Frame(self)
        view.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(view, highlightthickness=0, background='#eeeae1')
        scroll = ttk.Scrollbar(view, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.grid_frame = tk.Frame(self.canvas, background='#eeeae1')
        self.grid_window = self.canvas.create_window(0, 0, anchor='nw', window=self.grid_frame)
        self.canvas.bind('<Configure>', self.resize)
        self.grid_frame.bind('<Configure>', self.update_region)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.grid_frame.bind('<MouseWheel>', self.wheel)

    def wheel(self, event):
        self.canvas.yview_scroll(-round(event.delta / 120) * 3, 'units')
        return 'break'

    def update_region(self, _):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def resize(self, event):
        self.canvas.itemconfigure(self.grid_window, width=event.width)
        self.arrange(event.width)

    def arrange(self, width):
        columns = max(1, width // 222)
        if columns == self.columns:
            return
        self.columns = columns
        for i, tile in enumerate(self.tiles):
            tile.grid(row=i // columns, column=i % columns, padx=8, pady=8, sticky='nw')

    def refresh(self, library):
        for tile in self.tiles:
            tile.destroy()
        self.tiles.clear()
        self.columns = 0
        try:
            self.entries = library.entries()
        except sqlite3.Error as error:
            self.feedback.config(text=f'Não foi possível ler a biblioteca. {error}')
            return
        self.feedback.config(text='Abertos recentemente' if self.entries else
                             'Importe um PDF para começar sua biblioteca.')
        for entry in self.entries:
            tile = ttk.Frame(self.grid_frame, padding=10, width=205, height=254, relief='solid')
            tile.pack_propagate(False)
            number = entry.case_number
            action = ttk.Button(tile, command=lambda item=entry: self.open_entry(item))
            try:
                image = tk.PhotoImage(file=library.thumbnail(entry.key))
            except tk.TclError:
                action.configure(text='Abrir PDF', width=20)
            else:
                action.configure(image=image)
                action.image = image
            action.pack(pady=(0, 5))
            action.bind('<MouseWheel>', self.wheel)
            title = number or entry.title
            heading = ttk.Label(tile, text=title, wraplength=180, justify='center')
            heading.pack()
            if number:
                ttk.Label(tile, text=f'{entry.pages} páginas • p. {entry.position + 1}',
                          justify='center').pack(pady=(3, 0))
            else:
                ttk.Label(tile, text=f'{entry.pages} páginas • p. {entry.position + 1}').pack()
            for surface in (tile, heading):
                surface.bind('<MouseWheel>', self.wheel)
                surface.bind('<Button-1>', lambda _, item=entry: self.open_entry(item))
            self.tiles.append(tile)
        self.arrange(self.canvas.winfo_width())
        self.canvas.yview_moveto(0)
