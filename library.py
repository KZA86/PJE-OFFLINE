import hashlib
import json
import os
import sqlite3
import tempfile
import tkinter as tk
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from tkinter import ttk

import pymupdf

from updates import case_identity


@dataclass(frozen=True)
class LibraryEntry:
    key: str
    title: str
    pages: int
    position: int
    series: str = ''
    revision: int = 1
    number: str = ''
    new_ids: tuple = ()
    pending: tuple = ()
    missing: tuple = ()

    @property
    def new_label(self):
        return '1 ID novo' if len(self.new_ids) == 1 else f'{len(self.new_ids)} IDs novos'

    @property
    def case_number(self):
        return self.number or case_identity(self.title)


FETCH = (
    'SELECT d.key, d.title, d.pages, d.position, COALESCE(v.series, d.key), '
    'COALESCE(v.revision, 1), COALESCE(v.number, \'\'), v.added, v.pending, v.missing '
    'FROM documents d LEFT JOIN versions v ON v.document = d.key '
)


def read_entry(row):
    return LibraryEntry(*row[:7], *(tuple(json.loads(field)) if field else () for field in row[7:]))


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

            db.execute(
                'CREATE TABLE IF NOT EXISTS versions ('
                'document TEXT PRIMARY KEY REFERENCES documents(key), series TEXT NOT NULL, '
                'revision INTEGER NOT NULL, number TEXT NOT NULL, added TEXT, pending TEXT, missing TEXT, '
                'UNIQUE(series, revision))'
            )

    def pdf(self, key):
        return self.documents / f'{key}.pdf'

    def thumbnail(self, key):
        return self.documents / f'{key}.png'

    def entries(self):
        with closing(sqlite3.connect(self.database)) as db:
            return [read_entry(row) for row in db.execute(FETCH + 'ORDER BY d.opened DESC')]

    def families(self):
        # Use import order for versions, even after reopening an older PDF.
        families = {}
        for entry in self.entries():
            families.setdefault(entry.series, []).append(entry)
        return [sorted(items, key=lambda e: e.revision, reverse=True)
                for items in families.values()]

    def latest(self, key):
        return next(family[0] for family in self.families()
                    if any(entry.key == key for entry in family))

    def match(self, number):
        if not number:
            return None
        candidates = [family[0] for family in self.families() if family[0].case_number == number]
        if len(candidates) > 1:
            raise ValueError('Mais de um cadastro tem esse número. Use Atualizar autos na ficha desejada.')
        return candidates[0] if candidates else None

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

    def import_pdf(self, source, *, previous=None, review=None):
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
            with closing(sqlite3.connect(self.database)) as db:
                row = db.execute(FETCH + 'WHERE d.key = ?', (key,)).fetchone()
            if row and self.pdf(key).is_file() and self.thumbnail(key).is_file():
                return read_entry(row)
            report = None
            with pymupdf.open(staged) as pdf:
                if not pdf.is_pdf or pdf.needs_pass or not len(pdf):
                    raise ValueError('Selecione um PDF com páginas e sem senha.')
                pages = len(pdf)
                number = case_identity(source.stem, pdf)
                if not row and review:
                    previous = self.latest(previous.key) if previous else self.match(number)
                    if previous:
                        if number and previous.case_number and number != previous.case_number:
                            raise ValueError('O número do processo é diferente. Confira o arquivo selecionado.')
                        report = review(previous, pdf)
                        if report is None:
                            return None
                        if report is False:
                            previous = None
                            report = None
                first = pdf[0]
                scale = min(172 / first.rect.width, 158 / first.rect.height)
                thumbnail = first.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            return self.publish(staged, thumbnail, key, source.stem, pages, number, previous, report)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def publish(self, staged, thumbnail, key, title, pages, number, previous, report):
        # Keep both databases in one transaction, including the note and favorite copies.
        pdf_path = self.pdf(key)
        image_path = self.thumbnail(key)
        created = []
        with closing(sqlite3.connect(self.database)) as db:
            if report is not None:
                db.execute('ATTACH DATABASE ? AS records', (str(report.store.path),))
            try:
                db.execute('BEGIN IMMEDIATE')
                existing = db.execute(FETCH + 'WHERE d.key = ?', (key,)).fetchone()
                if not pdf_path.is_file():
                    os.replace(staged, pdf_path)
                    created.append(pdf_path)
                if not image_path.is_file():
                    created.append(image_path)
                    thumbnail.save(image_path)
                if existing:
                    db.commit()
                    return read_entry(existing)
                series, revision, position = key, 1, 0
                added = pending = missing = ()
                if report is not None:
                    series, revision = previous.series, previous.revision + 1
                    number = number or previous.case_number
                    position = report.position
                    added, pending, missing = report.added, report.pending, report.missing
                    report.store.copy_pages(db, key, report.mapping)
                db.execute(
                    'INSERT INTO documents (key, title, pages, position, opened) VALUES (?, ?, ?, ?, ?)',
                    (key, title, pages, position, time_ns()),
                )
                db.execute(
                    'INSERT INTO versions (document, series, revision, number, added, pending, missing) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (key, series, revision, number, json.dumps(added), json.dumps(pending), json.dumps(missing)),
                )
                entry = read_entry(db.execute(FETCH + 'WHERE d.key = ?', (key,)).fetchone())
                db.commit()
                return entry
            except Exception:
                for path in created:
                    path.unlink(missing_ok=True)
                db.rollback()
                raise


class LibraryHome(ttk.Frame):
    def __init__(self, root, open_entry, import_pdf, update_entry=None, show_history=None):
        super().__init__(root, padding=24)
        self.open_entry = open_entry
        self.update_entry = update_entry
        self.entries = []
        self.tiles = []
        self.columns = 0

        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 15))
        ttk.Label(toolbar, text='Biblioteca de processos',
                  font=('Segoe UI', 19, 'bold')).pack(side='left')
        ttk.Button(toolbar, text='Importar PDF', command=import_pdf).pack(side='right')
        if show_history:
            ttk.Button(toolbar, text='Histórico', command=show_history).pack(side='right', padx=6)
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
            families = library.families()
            self.entries = [family[0] for family in families]
        except sqlite3.Error as error:
            self.feedback.config(text=f'Não foi possível ler a biblioteca. {error}')
            return
        self.feedback.config(text='Abertos recentemente' if self.entries else
                             'Importe um PDF para começar sua biblioteca.')
        for family in families:
            entry = family[0]
            tile = ttk.Frame(self.grid_frame, padding=9, width=205, height=302, relief='solid')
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
            detail = ttk.Label(tile, text=f'{entry.pages} páginas • pág. {entry.position + 1}')
            detail.pack(pady=(2, 0))
            buttons = ttk.Frame(tile)
            buttons.pack(side='bottom', fill='x')
            if self.update_entry:
                ttk.Button(buttons, text='Atualizar autos',
                           command=lambda item=entry: self.update_entry(item)).pack(side='left')
            if len(family) > 1:
                ttk.Button(buttons, text=f'Versões ({len(family)})',
                           command=lambda versions=family: self.history(versions)).pack(side='right')
                summary = f'V{entry.revision} • {entry.new_label}'
                if entry.pending:
                    summary += ' • revisar'
                ttk.Label(tile, text=summary, foreground='#8d3324').pack(side='bottom', pady=4)
            for surface in (tile, heading, detail):
                surface.bind('<MouseWheel>', self.wheel)
                surface.bind('<Button-1>', lambda _, item=entry: self.open_entry(item))
            self.tiles.append(tile)
        self.arrange(self.canvas.winfo_width())
        self.canvas.yview_moveto(0)

    def history(self, versions):
        window = tk.Toplevel(self)
        window.transient(self.winfo_toplevel())
        window.title('Versões do processo')
        window.geometry('760x360')
        window.minsize(665, 325)
        window.bind('<Escape>', lambda _: window.destroy())
        area = ttk.Frame(window, padding=12)
        area.pack(fill='both', expand=True)
        ttk.Label(area, text=versions[0].case_number or versions[0].title,
                  font=('Segoe UI', -16, 'bold')).pack(anchor='w', pady=(0, 8))
        rows = ttk.Treeview(area, columns=('version', 'title', 'pages', 'added', 'pending'),
                            show='headings', selectmode='browse', height=7)
        for column, title, width in [('version', 'Versão', 75), ('title', 'Arquivo', 335),
                                     ('pages', 'Páginas', 84), ('added', 'IDs novos', 94),
                                     ('pending', 'A revisar', 90)]:
            rows.heading(column, text=title)
            rows.column(column, width=width, stretch=column == 'title')
        scrollbar = ttk.Scrollbar(area, orient='vertical', command=rows.yview)
        rows.configure(yscrollcommand=scrollbar.set)
        box = ttk.Frame(area)
        box.pack(fill='both', expand=True)
        scrollbar.pack(in_=box, side='right', fill='y')
        rows.pack(in_=box, side='left', fill='both', expand=True)
        for entry in versions:
            rows.insert('', 'end', iid=entry.key, values=(entry.revision, entry.title, entry.pages,
                        len(entry.new_ids) if entry.revision > 1 else '—', len(entry.pending)))
        rows.selection_set(versions[0].key)
        rows.focus(versions[0].key)
        summary = ttk.Label(area, wraplength=680)
        summary.pack(anchor='w', pady=7)

        def update_details(_=None):
            if not rows.selection():
                return
            item = next(e for e in versions if e.key == rows.selection()[0])
            message = f'Última leitura na página {item.position + 1} do PDF.'
            if item.pending:
                pages = ', '.join(str(n + 1) for n in item.pending[:15])
                if len(item.pending) > 15:
                    pages += '…'
                message += f' Confira as marcações na versão {item.revision - 1}, páginas {pages}.'
            summary.config(text=message)

        def visit(_=None):
            if rows.selection():
                entry = next(e for e in versions if e.key == rows.selection()[0])
                window.destroy()
                self.open_entry(entry)

        rows.bind('<<TreeviewSelect>>', update_details)
        rows.bind('<Double-1>', visit)
        rows.bind('<Return>', visit)
        ttk.Button(area, text='Abrir versão', command=visit).pack(anchor='e')
        update_details()
        window.grab_set()
        rows.focus_set()
