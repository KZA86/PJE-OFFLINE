import pymupdf, re, tkinter as tk
import base64
import ctypes
import json
import os
import sqlite3
import subprocess
from contextlib import closing, suppress
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import ttk, filedialog, messagebox, simpledialog
from tkinter import font as tkfont
from bisect import bisect_right
from datetime import datetime
from time import perf_counter

from library import LibraryHome, LocalLibrary
from updates import UpdateDialog, case_identity, compare_editions
from reader_ui import (BOLD, BRICK, CANVAS, FONT, HEADING, HOVER, ICONS, INK, PAPER,
                       RULE, STRIP, NotesPanel, action, divider, icon, label)

FOOTER = re.compile(r'Num\.\s*(\d+)\s*[-–]\s*P[aá]g\.\s*(\d+)', re.I)
INDEX_DATE = re.compile(r'\d{2}/\d{2}/\d{4}')
INDEX_TIME = re.compile(r'\d{2}:\d{2}')


def recognize_image(png, scale):
    script = Path(__file__).with_name('ocr_windows.ps1').read_text(encoding='utf-8')
    # Pass the bundled code separately from the page image, which uses stdin.
    command = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / (
        'System32/WindowsPowerShell/v1.0/powershell.exe'
    )
    result = subprocess.run(
        [str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
        input=png, capture_output=True, timeout=45,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode == 2:
        raise RuntimeError('Instale o recurso Reconhecimento óptico de caracteres '
                           'do idioma Português nas configurações do Windows.')
    if result.returncode != 0:
        raise RuntimeError('O Windows não conseguiu reconhecer o texto desta página.')
    return [
        (pymupdf.Rect(*(value / scale for value in word['box'])), word['text'], line_number)
        for line_number, line in enumerate(json.loads(result.stdout))
        for word in line
    ]


def table_index_rows(page, first_page):
    # This PJe layout puts ID, signature timestamp and title in separate
    # columns, even when text extraction merges several rows into one block.
    spans = [
        (span['bbox'][0], span['bbox'][1], span['text'].strip())
        for block in page.get_text('dict', flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']
        for line in block.get('lines', [])
        for span in line['spans']
    ]
    start = 0
    if first_page:
        header = {text: y for x, y, text in spans if text in ('Id.', 'Data da', 'Documento')
                  and 35 <= x <= 165}
        if len(header) != 3 or max(header.values()) - min(header.values()) > 2:
            return {}
        start = max(header.values()) + 2
    ids = sorted((y, text) for x, y, text in spans
                 if 35 <= x < 90 and y >= start and re.fullmatch(r'\d{5,}', text))
    rows = {}
    for i, (top, ident) in enumerate(ids):
        bottom = ids[i + 1][0] - 1 if i + 1 < len(ids) else page.rect.height
        row = sorted((y, x, text) for x, y, text in spans if text and top - 1 <= y < bottom)
        date = next((t for _, x, t in row if 90 <= x < 150 and INDEX_DATE.fullmatch(t)), '')
        time = next((t for _, x, t in row if 90 <= x < 150 and INDEX_TIME.fullmatch(t)), '')
        title = ' '.join(t for _, x, t in row if 160 <= x < 164)
        if date and time and title:
            rows[ident] = (title, f'{date} {time}')
    return rows


def index(doc):
    groups=[]; dates={}; issues=[]
    table = {}
    positions = {}
    table_position = -1
    for i,p in enumerate(doc):
        t=p.get_text(); h=re.findall(r'Documento\s+id\s+(\d+)\s*[-–]\s*([^\n]+)',t,re.I); f=FOOTER.findall(t)
        if not groups or groups[-1]['id']=='Índice':
            if not f and (i == 0 or table):
                table.update(table_index_rows(p, i == 0))
            for m in re.finditer(r'(\d{5,})\s*\n\s*(\d{1,4})\s*\n\s*(\d{2}/\d{2}/\d{4})\s*\n\s*(\d{2}:\d{2})',t): dates[m[1]+m[2]]=m[3]+' '+m[4]
        # Legacy exports append their outer stamps after embedded documents.
        candidates=[x for x in h if x[0] in dates] or h
        ident,name=candidates[-1] if candidates else ('Índice','Capa e índice') if not f and (not groups or groups[-1]['id']=='Índice') else (f[-1][0],'Documento') if f else ('Não identificado','Revisão necessária')
        nums=[int(n) for k,n in f if k==ident]; num=nums[-1] if nums else None
        if table and f:
            # The table order and local page sequence distinguish the outer
            # stamp when embedded pages carry their own PJe footer.
            if not positions:
                positions = {key: j for j, key in enumerate(table)}
            previous = groups[-1] if groups else None
            stamped = [(key, int(n)) for key, n in f]
            expected = [
                (key, n) for key, n in stamped
                if (positions.get(key) == table_position + 1 and n == 1)
                or (previous and key == previous['id'] and n == len(previous['pages']) + 1)
            ]
            indexed = [(key, n) for key, n in stamped if key in table]
            ident, num = (expected or indexed or stamped)[0]
            name, _ = table.get(ident, (name if candidates else 'Documento', ''))
            if ident in positions:
                table_position = positions[ident]
        if not groups or groups[-1]['id']!=ident or (num==1 and groups[-1]['id']==ident):
            date = table[ident][1] if ident in table else dates.get(ident, '')
            groups.append(dict(id=ident,name=name,date=date,pages=[],numbers=[]))
        g=groups[-1];g['pages'].append(i);g['numbers'].append(num)
        if ident not in ('Índice',) and (num!=len(g['pages'])): issues.append(i+1)
    return groups,issues

ORIGINAL = 'Ordem original do PDF'
REVERSED = 'Inverter ordem do PDF'
OLDEST = 'Mais antigos primeiro (data)'
NEWEST = 'Mais recentes primeiro (data)'


def ordered_groups(groups, order):
    fixed, pieces = [], []
    for item in enumerate(groups):
        (fixed if item[1]['id'] == 'Índice' else pieces).append(item)
    if order == REVERSED:
        pieces.reverse()
    elif order in (OLDEST, NEWEST):
        dated, undated = [], []
        for item in pieces:
            try:
                date = datetime.strptime(item[1]['date'], '%d/%m/%Y %H:%M')
            except ValueError:
                undated.append(item)
            else:
                dated.append((date, item))
        dated.sort(key=lambda pair: pair[0], reverse=order == NEWEST)
        pieces = [item for _, item in dated] + undated
    return fixed + pieces


class ContentSearch:
    def __init__(self, app):
        self.app = app
        self.window = tk.Toplevel(app.r)
        self.window.title('Busca no conteúdo do PDF')
        self.window.geometry('800x450')
        self.window.transient(app.r)
        self.window.protocol('WM_DELETE_WINDOW', self.hide)
        self.window.bind('<Escape>', lambda _: self.hide())
        self.job = None

        controls = ttk.Frame(self.window, padding=8)
        controls.pack(fill='x')
        self.query = tk.StringVar()
        self.entry = ttk.Entry(controls, textvariable=self.query)
        self.entry.pack(side='left', fill='x', expand=True)
        self.entry.bind('<Return>', self.start)
        ttk.Button(controls, text='Buscar', command=self.start).pack(side='left', padx=6)
        self.stop_button = ttk.Button(controls, text='Parar', command=self.cancel, state='disabled')
        self.stop_button.pack(side='left')
        self.status = ttk.Label(self.window, padding=(8, 0, 8, 8))
        self.status.pack(fill='x')

        panel = ttk.Frame(self.window, padding=(8, 0, 8, 8))
        panel.pack(fill='both', expand=True)
        self.results = ttk.Treeview(panel, columns=('page', 'id', 'snippet'),
                                    show='headings', selectmode='browse')
        for column, label, width in [('page', 'Pág. PDF', 80), ('id', 'ID', 115),
                                     ('snippet', 'Trecho', 550)]:
            self.results.heading(column, text=label)
            self.results.column(column, width=width, stretch=column == 'snippet')
        scroll = ttk.Scrollbar(panel, orient='vertical', command=self.results.yview)
        self.results.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.results.pack(side='left', fill='both', expand=True)
        self.results.bind('<Double-1>', self.open_row)
        self.results.bind('<Return>', self.open_row)
        self.reset()

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.entry.focus_set()
        self.entry.selection_range(0, 'end')

    def hide(self):
        self.cancel()
        self.window.withdraw()

    def reset(self):
        self.cancel()
        self.results.delete(*self.results.get_children())
        self.status.config(text='Digite um termo para buscar no texto do PDF.')

    def cancel(self):
        if self.job is not None:
            self.window.after_cancel(self.job)
            self.job = None
            self.status.config(text=f'Busca interrompida • {self.matches} páginas encontradas')
        self.stop_button.configure(state='disabled')

    def start(self, _=None):
        self.reset()
        query = ' '.join(self.query.get().split())
        if not query:
            return
        self.pattern = re.compile(re.escape(query), re.IGNORECASE)
        self.pieces = {
            page: group['id'] for group in self.app.groups for page in group['pages']
        }
        self.page = self.matches = self.failed = 0
        self.stop_button.configure(state='normal')
        self.job = self.window.after(1, self.scan)

    def scan(self):
        document = self.app.doc
        deadline = perf_counter() + 0.025
        while self.page < len(document):
            self.scan_page(document, self.page)
            self.page += 1
            if perf_counter() >= deadline:
                break
        if self.page < len(document):
            self.status.config(text=f'Buscando… {self.page}/{len(document)} páginas • '
                                    f'{self.matches} encontradas')
            self.job = self.window.after(1, self.scan)
        else:
            self.job = None
            self.stop_button.configure(state='disabled')
            message = f'{self.matches} páginas encontradas em {len(document)} pesquisadas'
            if self.failed:
                message += f' • {self.failed} páginas com erro de leitura'
            self.status.config(text=message)

    def scan_page(self, document, number):
        try:
            native = ' '.join(document[number].get_text(sort=True).split())
        except (RuntimeError, ValueError):
            self.failed += 1
            native = ''
        recognized = ' '.join(word for _, word, _ in self.app.ocr_pages.get(number, ()))
        for content in (native, recognized):
            match = self.pattern.search(content)
            if match:
                start, end = max(0, match.start() - 30), min(len(content), match.end() + 75)
                snippet = ('…' if start else '') + content[start:end] + ('…' if end < len(content) else '')
                self.results.insert('', 'end', iid=str(number),
                                    values=(number + 1, self.pieces.get(number, ''), snippet))
                self.matches += 1
                break

    def open_row(self, event):
        selected = self.results.selection()
        row = self.results.identify_row(event.y) if event.type == tk.EventType.ButtonPress else (
            selected[0] if selected else ''
        )
        if row:
            self.hide()
            self.app.show_pdf_page(int(row))
            return 'break'


def corrected_groups(groups, pieces):
    # None means that the saved pages no longer line up with the automatic division.
    first, last = pieces[0]['pages'][0], pieces[-1]['pages'][-1]
    start = next((i for i, group in enumerate(groups) if group['pages'][0] == first), None)
    stop = next((i + 1 for i, group in enumerate(groups) if group['pages'][-1] == last), None)
    if start is None or stop is None:
        return None
    return groups[:start] + pieces + groups[stop:]


def dependent_corrections(saved, chosen):
    # A later correction on the same pages was made on top of the removed one.
    removed, ranges = set(), []
    for ident, document, _, pieces, _ in saved:
        first, last = pieces[0]['pages'][0], pieces[-1]['pages'][-1]
        if ident in chosen or any(document == other and first <= end and start <= last
                                  for other, start, end in ranges):
            removed.add(ident)
            ranges.append((document, first, last))
    return removed


class PageRecords:
    def __init__(self, path, document_key):
        self.path = path
        self.document_key = document_key
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as database, database:
            database.execute(
                'CREATE TABLE IF NOT EXISTS notes ('
                'document TEXT NOT NULL, page INTEGER NOT NULL, body TEXT NOT NULL, '
                'PRIMARY KEY (document, page))'
            )

            database.execute(
                'CREATE TABLE IF NOT EXISTS favorites ('
                'document TEXT NOT NULL, page INTEGER NOT NULL, '
                'PRIMARY KEY (document, page))'
            )
            columns = {row[1] for row in database.execute('PRAGMA table_info(notes)')}
            if 'updated' not in columns:
                database.execute('ALTER TABLE notes ADD COLUMN updated TEXT')
            database.execute(
                'CREATE TABLE IF NOT EXISTS ocr ('
                'document TEXT NOT NULL, page INTEGER NOT NULL, words TEXT NOT NULL, '
                'updated TEXT NOT NULL, PRIMARY KEY (document, page))'
            )
            database.execute(
                'CREATE TABLE IF NOT EXISTS corrections ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, kind TEXT NOT NULL, '
                'pieces TEXT NOT NULL, updated TEXT NOT NULL)'
            )

    def ocr(self):
        with closing(sqlite3.connect(self.path)) as database:
            return {page: [(pymupdf.Rect(box), word, line) for box, word, line in json.loads(words)]
                    for page, words in database.execute(
                        'SELECT page, words FROM ocr WHERE document = ?', (self.document_key,))}

    def save_ocr(self, page, words):
        if not words:
            self.forget([(self.document_key, page)], ())
            return
        content = json.dumps([(tuple(box), word, line) for box, word, line in words], ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute('INSERT OR REPLACE INTO ocr VALUES (?, ?, ?, ?)',
                             (self.document_key, page, content, datetime.now().isoformat(' ', 'seconds')))

    def ocr_list(self, document=None):
        with closing(sqlite3.connect(self.path)) as database:
            return database.execute(
                'SELECT document, page, json_array_length(words), updated FROM ocr '
                'WHERE ? IS NULL OR document = ?', (document, document)).fetchall()

    def corrections(self, document=None):
        with closing(sqlite3.connect(self.path)) as database:
            return [(ident, key, kind, json.loads(pieces), updated)
                    for ident, key, kind, pieces, updated in database.execute(
                        'SELECT id, document, kind, pieces, updated FROM corrections '
                        'WHERE ? IS NULL OR document = ? ORDER BY id', (document, document))]

    def add_correction(self, kind, pieces):
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                'INSERT INTO corrections (document, kind, pieces, updated) VALUES (?, ?, ?, ?)',
                (self.document_key, kind, json.dumps(pieces, ensure_ascii=False),
                 datetime.now().isoformat(' ', 'seconds')))

    def forget(self, ocr, corrections):
        with closing(sqlite3.connect(self.path)) as database:
            # Overwrite the text of the case files instead of only unlinking it.
            database.execute('PRAGMA secure_delete = ON')
            with database:
                database.executemany('DELETE FROM ocr WHERE document = ? AND page = ?', ocr)
                database.executemany('DELETE FROM corrections WHERE id = ?',
                                     [(ident,) for ident in corrections])
            with suppress(sqlite3.Error):
                database.execute('VACUUM')

    def note_dates(self):
        with closing(sqlite3.connect(self.path)) as database:
            return dict(database.execute(
                'SELECT page, updated FROM notes WHERE document = ? AND updated IS NOT NULL',
                (self.document_key,),
            ))

    def favorites(self):
        with closing(sqlite3.connect(self.path)) as database, database:
            return [page for (page,) in database.execute(
                'SELECT page FROM favorites WHERE document = ? ORDER BY page',
                (self.document_key,),
            )]

    def set_favorite(self, page, marked):
        with closing(sqlite3.connect(self.path)) as database, database:
            if marked:
                database.execute('INSERT OR IGNORE INTO favorites (document, page) VALUES (?, ?)',
                                 (self.document_key, page))
            else:
                database.execute('DELETE FROM favorites WHERE document = ? AND page = ?',
                                 (self.document_key, page))

    def list(self):
        with closing(sqlite3.connect(self.path)) as database:
            return dict(database.execute(
                'SELECT page, body FROM notes WHERE document = ? ORDER BY page',
                (self.document_key,),
            ))

    def save(self, page, body):
        self.save_many({page: body})

    def save_many(self, changes):
        today = datetime.now().strftime('%d/%m/%Y')
        with closing(sqlite3.connect(self.path)) as database, database:
            database.executemany(
                'INSERT INTO notes (document, page, body, updated) VALUES (?, ?, ?, ?) '
                'ON CONFLICT (document, page) DO UPDATE SET body = excluded.body, updated = excluded.updated',
                [(self.document_key, page, body, today) for page, body in changes.items()],
            )
        return today

    def copy_pages(self, database, destination, mapping):
        # The library transaction has attached the annotations database as records.
        database.execute('CREATE TEMP TABLE page_map (source INTEGER PRIMARY KEY, target INTEGER UNIQUE)')
        database.executemany('INSERT INTO page_map VALUES (?, ?)', mapping.items())
        database.execute(
            'INSERT INTO records.notes(document, page, body, updated) '
            'SELECT ?, m.target, n.body, n.updated FROM records.notes n '
            'JOIN page_map m ON m.source = n.page WHERE n.document = ?',
            (destination, self.document_key),
        )
        database.execute(
            'INSERT INTO records.favorites(document, page) '
            'SELECT ?, m.target FROM records.favorites f '
            'JOIN page_map m ON m.source = f.page WHERE f.document = ?',
            (destination, self.document_key),
        )
        database.execute(
            'INSERT OR IGNORE INTO records.ocr(document, page, words, updated) '
            'SELECT ?, m.target, o.words, o.updated FROM records.ocr o '
            'JOIN page_map m ON m.source = o.page WHERE o.document = ?',
            (destination, self.document_key),
        )

    def delete(self, page):
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute('DELETE FROM notes WHERE document = ? AND page = ?',
                             (self.document_key, page))


class FavoritesDialog:
    def __init__(self, app, store, current_page):
        self.app = app
        self.store = store
        self.current_page = current_page
        self.pages = store.favorites()
        self.window = tk.Toplevel(app.r)
        self.window.title('Favoritos do PDF')
        self.window.geometry('640x360')
        self.window.transient(app.r)
        self.window.bind('<Escape>', lambda _: self.window.destroy())
        controls = ttk.Frame(self.window, padding=8)
        controls.pack(fill='x')
        self.mark = ttk.Button(controls, command=self.toggle_current)
        self.mark.pack(side='left')
        self.remove_button = ttk.Button(controls, text='Remover selecionado', command=self.remove)
        self.remove_button.pack(side='left', padx=6)
        self.go_button = ttk.Button(controls, text='Ir à página', command=self.go)
        self.go_button.pack(side='left')
        panel = ttk.Frame(self.window, padding=(8, 0, 8, 8))
        panel.pack(fill='both', expand=True)
        self.listing = ttk.Treeview(panel, columns=('page', 'id', 'name'),
                                    show='headings', selectmode='browse')
        for column, label, width in [('page', 'Pág. PDF', 85), ('id', 'ID', 120),
                                     ('name', 'Documento', 390)]:
            self.listing.heading(column, text=label)
            self.listing.column(column, width=width, stretch=column == 'name')
        scrollbar = ttk.Scrollbar(panel, orient='vertical', command=self.listing.yview)
        self.listing.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.listing.pack(side='left', fill='both', expand=True)
        self.listing.bind('<<TreeviewSelect>>', self.update_selection)
        self.listing.bind('<Return>', self.go)
        self.listing.bind('<Double-1>', self.go)
        self.refresh(current_page)
        self.window.grab_set()

    def refresh(self, selected):
        self.listing.delete(*self.listing.get_children())
        for page in self.pages:
            _, group = self.app.find_pdf_page(page)
            self.listing.insert('', 'end', iid=str(page),
                                values=(page + 1, group['id'], group['name']))
        if self.listing.exists(str(selected)):
            self.listing.selection_set(str(selected))
            self.listing.see(str(selected))
        action = 'Desmarcar' if self.current_page in self.pages else 'Favoritar'
        self.mark.config(text=f'{action} pág. {self.current_page + 1}')
        self.update_selection()

    def update_selection(self, _=None):
        state = 'normal' if self.listing.selection() else 'disabled'
        self.go_button.config(state=state)
        self.remove_button.config(state=state)

    def change(self, page, marked):
        try:
            self.store.set_favorite(page, marked)
            self.pages = self.store.favorites()
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao atualizar favoritos', str(error), parent=self.window)
            return
        self.refresh(page)

    def toggle_current(self):
        self.change(self.current_page, self.current_page not in self.pages)

    def remove(self):
        selection = self.listing.selection()
        if selection:
            self.change(int(selection[0]), False)

    def go(self, event=None):
        selection = self.listing.selection()
        row = selection[0] if selection else ''
        if event is not None and event.type == tk.EventType.ButtonPress:
            row = self.listing.identify_row(event.y)
        if row:
            self.window.destroy()
            self.app.show_pdf_page(int(row))
        return 'break'


class HistoryDialog:
    def __init__(self, app, store, document, titles):
        self.app = app
        self.store = store
        self.document = document
        self.titles = titles
        self.rows = {}
        self.window = tk.Toplevel(app.r)
        self.window.title('Histórico de OCR e correções')
        self.window.geometry('860x440')
        self.window.minsize(700, 300)
        self.window.transient(app.r)
        self.window.bind('<Escape>', lambda _: self.window.destroy())
        controls = ttk.Frame(self.window, padding=8)
        controls.pack(fill='x')
        self.remove_button = ttk.Button(controls, text='Excluir selecionados', command=self.remove)
        self.remove_button.pack(side='left')
        self.go_button = ttk.Button(controls, text='Ir à página', command=self.go)
        self.go_button.pack(side='left', padx=6)
        self.clear_button = ttk.Button(controls, text='Limpar tudo', command=self.clear)
        self.clear_button.pack(side='right')
        self.clear_ocr_button = ttk.Button(controls, text='Limpar cache de OCR',
                                           command=lambda: self.clear('ocr'))
        self.clear_ocr_button.pack(side='right', padx=6)
        self.everything = tk.BooleanVar(value=document is None)
        if document is not None:
            ttk.Checkbutton(self.window, text='Mostrar todos os processos', variable=self.everything,
                            command=self.refresh).pack(anchor='w', padx=8, pady=(0, 6))
        self.summary = ttk.Label(self.window, padding=8)
        self.summary.pack(side='bottom', fill='x')
        panel = ttk.Frame(self.window, padding=(8, 0))
        panel.pack(fill='both', expand=True)
        self.listing = ttk.Treeview(panel, columns=('case', 'page', 'kind', 'detail', 'date'),
                                    show='headings', selectmode='extended')
        for column, title, width in [('case', 'Processo', 215), ('page', 'Pág. PDF', 75),
                                     ('kind', 'Tipo', 110), ('detail', 'Detalhe', 250),
                                     ('date', 'Data', 125)]:
            self.listing.heading(column, text=title)
            self.listing.column(column, width=width, stretch=column in ('case', 'detail'))
        scrollbar = ttk.Scrollbar(panel, orient='vertical', command=self.listing.yview)
        self.listing.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.listing.pack(side='left', fill='both', expand=True)
        self.listing.bind('<<TreeviewSelect>>', self.update_selection)
        self.listing.bind('<Return>', self.go)
        self.listing.bind('<Double-1>', self.go)
        self.listing.bind('<Delete>', self.remove)
        self.listing.bind('<Control-a>', self.select_all)
        try:
            self.refresh()
        except sqlite3.Error:
            self.window.destroy()
            raise
        self.window.grab_set()
        self.listing.focus_set()

    def refresh(self):
        document = None if self.everything.get() else self.document
        items = [(updated, 'ocr', key, page, None, 'OCR',
                  '1 palavra' if count == 1 else f'{count} palavras')
                 for key, page, count, updated in self.store.ocr_list(document)]
        self.saved = self.store.corrections(document)
        for ident, key, kind, pieces, updated in self.saved:
            items.append((updated, 'correction', key, pieces[-1]['pages'][0], ident, kind,
                          'ID ' + ' e '.join(piece['id'] for piece in pieces)))
        self.rows.clear()
        self.listing.delete(*self.listing.get_children())
        self.listing.configure(displaycolumns='#all' if document is None else
                               ('page', 'kind', 'detail', 'date'))
        for updated, source, key, page, ident, kind, detail in sorted(
                items, key=lambda item: item[0], reverse=True):
            row = self.listing.insert('', 'end', values=(
                self.titles.get(key, 'Fora da biblioteca'), page + 1, kind, detail,
                datetime.fromisoformat(updated).strftime('%d/%m/%Y %H:%M')))
            self.rows[row] = source, key, page, ident
        self.update_selection()

    def describe(self, rows):
        pages = sum(self.rows[row][0] == 'ocr' for row in rows)
        corrections = len(rows) - pages
        return (('1 página com OCR' if pages == 1 else f'{pages} páginas com OCR') + ' e ' +
                ('1 correção de divisão' if corrections == 1 else f'{corrections} correções de divisão'))

    def update_selection(self, _=None):
        selected = self.listing.selection()
        self.remove_button.config(state='normal' if selected else 'disabled')
        current = len(selected) == 1 and self.rows[selected[0]][1] == self.document
        self.go_button.config(state='normal' if current else 'disabled')
        self.clear_button.config(state='normal' if self.rows else 'disabled')
        self.clear_ocr_button.config(state='normal' if any(
            row[0] == 'ocr' for row in self.rows.values()) else 'disabled')
        self.summary.config(text=self.describe(self.rows) if self.rows else
                            'Nenhum OCR ou correção de divisão no histórico.')

    def select_all(self, _):
        self.listing.selection_set(self.listing.get_children())
        return 'break'

    def remove(self, _=None):
        if self.listing.selection():
            self.forget('Excluir do histórico', self.listing.selection())

    def clear(self, source=None):
        self.forget('Limpar histórico', [row for row, item in self.rows.items()
                                         if source in (None, item[0])])

    def forget(self, title, rows):
        chosen = {self.rows[row][3] for row in rows if self.rows[row][0] == 'correction'}
        removed = dependent_corrections(self.saved, chosen)
        rows = set(rows) | {row for row, item in self.rows.items() if item[3] in removed}
        scope = 'de todos os processos' if self.everything.get() else 'deste PDF'
        question = f'Excluir {self.describe(rows)} {scope}?'
        if len(removed) > len(chosen):
            question += ('\n\nA lista inclui correções posteriores feitas nas mesmas páginas, '
                         'porque dependem das selecionadas.')
        question += ('\n\nAs anotações, os favoritos e os PDFs são mantidos. '
                     'Esta ação não pode ser desfeita.')
        if not messagebox.askyesno(title, question, icon='warning', default='no', parent=self.window):
            return
        try:
            self.store.forget([self.rows[row][1:3] for row in rows if self.rows[row][0] == 'ocr'], removed)
            self.refresh()
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao excluir', str(error), parent=self.window)
            return
        self.app.reload_saved_work()

    def go(self, event=None):
        selection = self.listing.selection()
        row = selection[0] if len(selection) == 1 else ''
        if event is not None and event.type == tk.EventType.ButtonPress:
            row = self.listing.identify_row(event.y)
        if row and self.rows[row][1] == self.document:
            self.window.destroy()
            self.app.show_pdf_page(self.rows[row][2])
        return 'break'


class App:
    def __init__(self,root):
        self.r = root
        root.title('Autos • PJe Offline')
        root.iconbitmap(default=str(Path(__file__).with_name('icone.ico')))
        root.geometry('1250x800')
        root.configure(bg=STRIP)
        self.doc = self.g = None
        self.groups = self.base_groups = []
        self.pos = 0
        self.zoom = 1.
        self.tops = []
        self.sizes = []
        self.tiles = {}
        self.layout_width = self.layout_height = 1
        self.refresh_job = None
        self.hand_mode = tk.BooleanVar(value=False)
        self.text_page = None
        self.text_words = []
        self.text_anchor = self.text_end = 0
        self.selecting_text = False
        self.ocr_pages = {}
        self.ocr_running = False
        self.content_search = None
        self.page_records = None
        self.library = None
        self.library_key = None
        self.current_entry = None
        self.new_ids = set()
        self.only_new = tk.BooleanVar(value=False)
        self.position_job = None
        self.pending_position = None
        self.reader = tk.Frame(root, bg=RULE)
        self.message_job = None
        self.notes_unavailable = False
        self.dragging = False
        self.auto_anchor = None
        self.auto_marker = None
        self.auto_job = None
        self.auto_target = None
        self.auto_row_offset = 0.0
        self.division_history = []
        self.skipped_corrections = 0
        self.index_alerts = 0
        root.protocol('WM_DELETE_WINDOW', self.close)
        left, right = self.build_reader()
        self.q = tk.StringVar()
        self.filter_entry = ttk.Entry(left, textvariable=self.q, font=FONT)
        self.filter_entry.pack(fill='x', ipady=3)
        self.q.trace_add('write', lambda *_: self.populate())
        self.order = tk.StringVar(value=ORIGINAL)
        order_box = ttk.Combobox(left, textvariable=self.order, values=[ORIGINAL, REVERSED, OLDEST, NEWEST],
                                 state='readonly', font=FONT)
        order_box.pack(fill='x', pady=7)
        order_box.bind('<<ComboboxSelected>>', lambda _: self.populate())
        self.group_by_date = tk.BooleanVar(value=False)
        ttk.Checkbutton(left, text='Agrupar por data', variable=self.group_by_date,
                        command=self.populate).pack(anchor='w', pady=(0, 5))
        self.new_filter = ttk.Checkbutton(left, text='Somente peças novas', variable=self.only_new,
                                         command=self.populate)
        listing = self.piece_listing = ttk.Frame(left, width=425, height=300)
        listing.pack(fill='both', expand=True)
        listing.grid_propagate(False)
        listing.columnconfigure(0, weight=1)
        listing.rowconfigure(0, weight=1)
        style = ttk.Style(root)
        style.configure('Pieces.Treeview', rowheight=28, font=('Segoe UI', -13),
                        background=PAPER, fieldbackground=PAPER, foreground=INK)
        style.map('Pieces.Treeview', background=[('selected', BRICK)], foreground=[('selected', 'white')])
        self.tree = ttk.Treeview(listing, style='Pieces.Treeview', columns=('date', 'n', 'id', 'document'), show='headings',
                                 selectmode='browse')
        self.tree.heading('#0', text='Data')
        self.tree.column('#0', width=115, stretch=False)
        for column, label, width in [('date', 'Data', 95), ('n', 'Págs.', 45),
                                     ('id', 'ID', 115), ('document', 'Documento', 265)]:
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, stretch=False)
        self.tree.tag_configure('new', foreground=BRICK, background='#fae9e2')
        self.tree.grid(row=0, column=0, sticky='nsew')
        list_y = ttk.Scrollbar(listing, orient='vertical', command=self.tree.yview)
        list_x = ttk.Scrollbar(listing, orient='horizontal', command=self.tree.xview)
        list_y.grid(row=0, column=1, sticky='ns')
        list_x.grid(row=1, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=list_y.set, xscrollcommand=list_x.set)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree_font = tkfont.Font(root=root, family='Segoe UI', size=-13)
        self.id_width = 88
        self.build_navigation(right)
        area = ttk.Frame(right)
        area.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(area, bg=CANVAS, highlightthickness=0,
                                takefocus=True, xscrollincrement=1, yscrollincrement=1)
        ys = ttk.Scrollbar(area, orient='vertical', command=self.canvas.yview)
        xs = ttk.Scrollbar(area, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=lambda first, last: self.on_scroll(ys, first, last),
                              xscrollcommand=lambda first, last: self.horizontal_scroll(xs, first, last))
        ys.pack(side='right', fill='y')
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<Configure>', self.resize)
        self.canvas.bind('<ButtonPress-1>', self.start_drag)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.stop_drag)
        self.canvas.bind('<Control-c>', self.copy_text)
        for target in (self.canvas, self.tree):
            target.bind('<ButtonPress-2>', self.toggle_auto_scroll)
            for event in ('<FocusOut>', '<Leave>'):
                target.bind(event, self.stop_scroll_on_exit)
        for event in ('<ButtonPress-1>', '<MouseWheel>'):
            self.tree.bind(event, self.stop_auto_scroll)
        root.bind('<KeyPress-h>', self.toggle_hand)
        root.bind('<KeyPress-H>', self.toggle_hand)
        root.bind('<Escape>', self.stop_auto_scroll)
        root.bind('<Control-f>', self.show_content_search)
        self.reader.bind('<Configure>', self.adapt_reader)
        self.r.bind('<F4>', self.toggle_piece_shortcut)
        self.r.bind('<F6>', self.toggle_note_shortcut)
        root.bind('<Control-s>', self.save_current_note)
        self.library_home = LibraryHome(root, self.open_library_entry, self.open, self.import_document,
                                        self.show_history)
        self.show_library()

    def build_reader(self):
        self.r.minsize(880, 565)
        self.reader.configure(bg=RULE)
        self.reader.columnconfigure(2, weight=1)
        self.reader.rowconfigure(1, weight=1)
        self.auto_fit = True
        self.fit_job = None
        self.file_title = tk.StringVar()
        self.process_title = ''
        self.case_font = tkfont.Font(family='Segoe UI', size=-16)
        self.percent = tk.StringVar(value='100%')
        self.pdf_number = tk.StringVar()
        self.pageno = tk.StringVar()

        self.header = header = tk.Frame(self.reader, bg=STRIP, height=48, padx=13)
        header.grid(row=0, column=0, columnspan=4, sticky='ew', pady=(0, 1))
        header.pack_propagate(False)
        brand = label(header, 'PJe', ('Segoe UI', -20, 'bold'))
        brand.config(fg=BRICK)
        brand.pack(side='left')
        label(header, ' Offline', ('Segoe UI', -20, 'bold')).pack(side='left', padx=(0, 9))
        divider(header)
        icon(header, 'library', 'Biblioteca', self.show_library).pack(side='left')
        action(header, 'Biblioteca', self.show_library).pack(side='left')
        divider(header)
        self.tools_button = icon(header, 'menu', 'Mais ferramentas', self.open_tools)
        self.tools_button.pack(side='right')
        self.tools_menu = tk.Menu(self.tools_button, tearoff=False, font=FONT)
        self.tools_menu.add_command(label='Importar PDF…', command=self.open)
        self.tools_menu.add_command(label='Atualizar autos…', command=lambda: self.import_document(self.current_entry))
        self.tools_menu.add_command(label='Exportar peça…', command=self.export)
        self.correction_menu = tk.Menu(self.tools_menu, tearoff=False,
                                       postcommand=self.update_correction_menu)
        for name, fn in [('Dividir na página atual…', self.split_group),
                         ('Unir à peça anterior no PDF…', lambda: self.merge_group(-1)),
                         ('Unir à próxima peça no PDF…', lambda: self.merge_group(1)),
                         ('Alterar ID da peça…', self.edit_group_id)]:
            self.correction_menu.add_command(label=name, command=fn)
        self.correction_menu.add_separator()
        self.correction_menu.add_command(label='Desfazer última correção', command=self.undo_division)
        self.tools_menu.add_cascade(label='Corrigir divisões', menu=self.correction_menu)
        self.tools_menu.add_command(label='Histórico de OCR e correções…', command=self.show_history)
        self.tools_menu.add_command(label='Detalhes da leitura', command=lambda: messagebox.showinfo(
            'Leitura do PDF', self.document_status(), parent=self.r))
        self.tools_menu.add_checkbutton(label='Mão (H)', variable=self.hand_mode,
                                        command=self.update_cursor)
        self.tools_menu.add_command(label='Ajustar largura', command=self.fit_width)
        self.tools_menu.add_command(label='Anotações', command=self.toggle_notes, accelerator='F6')
        self.tools_menu.add_command(label='Copiar ID e página', command=self.copy)
        self.tools_menu.add_command(label='Copiar texto selecionado', command=self.copy_text, accelerator='Ctrl+C')
        self.tools_menu.add_command(label='OCR da página', command=self.start_ocr)
        self.ocr_menu_index = self.tools_menu.index('end')
        self.today = label(header, datetime.now().strftime('%d/%m/%Y'), font=('Segoe UI', -16))
        self.today.pack(side='right', padx=12)
        search = tk.Frame(header, bg='white', highlightthickness=1, highlightbackground=RULE)
        search.pack(side='right', padx=12)
        icon(search, 'search', 'Buscar no PDF (Ctrl+F)', self.show_content_search, 16).pack(side='left')
        self.search_action = action(search, 'Buscar no PDF', self.show_content_search, anchor='w', width=16)
        self.search_action.pack(side='left')
        zoom = tk.Frame(header, bg=STRIP)
        zoom.pack(side='right', padx=4)
        icon(zoom, 'minus', 'Diminuir zoom', lambda: self.scale(.8)).pack(side='left')
        self.zoom_box = ttk.Combobox(zoom, textvariable=self.percent, width=7, font=FONT,
                                     values=('Ajustar', '50%', '75%', '90%', '100%', '110%',
                                             '125%', '150%', '200%', '250%', '300%'))
        self.zoom_box.pack(side='left', padx=3)
        self.zoom_box.bind('<<ComboboxSelected>>', self.change_zoom)
        self.zoom_box.bind('<Return>', self.change_zoom)
        icon(zoom, 'plus', 'Aumentar zoom', lambda: self.scale(1.25)).pack(side='left')
        label(header, ICONS['file'], ('Segoe MDL2 Assets', -17)).pack(side='left', padx=(6, 8))
        self.case_label = label(header, textvariable=self.file_title, font=self.case_font)
        self.case_label.pack(side='left', fill='x', expand=True)
        self.case_label.bind('<Configure>', self.fit_case_title)

        self.rail = tk.Frame(self.reader, bg=STRIP, width=56)
        self.rail.grid(row=1, column=0, sticky='nsw')
        self.rail.pack_propagate(False)
        self.rail_buttons = {}
        for name, hint, callback in [
            ('pieces', 'Peças do processo', self.toggle_pieces),
            ('search', 'Buscar no PDF (Ctrl+F)', self.show_content_search),
            ('favorites', 'Favoritos', self.show_favorites),
            ('hand', 'Mão (H)', self.switch_hand),
            ('notes', 'Anotações', self.toggle_notes),
        ]:
            button = icon(self.rail, name, hint, callback, 20)
            button.pack(fill='x', padx=6, pady=(7, 1), ipady=4)
            self.rail_buttons[name] = button
        self.hand_mode.trace_add('write', lambda *_: self.update_rail())
        self.pieces = tk.Frame(self.reader, bg=PAPER, width=400, padx=10, pady=8)
        self.pieces.pack_propagate(False)
        left = self.pieces
        top = tk.Frame(left, bg=PAPER)
        top.pack(fill='x', pady=(0, 7))
        label(top, 'Peças do processo', HEADING).pack(side='left')
        icon(top, 'shrink', 'Recolher peças', self.toggle_pieces).pack(side='right')
        label(left, 'Buscar ID, nome ou data', ('Segoe UI', -13)).pack(anchor='w', pady=(0, 3))
        self.notes_panel = NotesPanel(self.reader, self)
        self.notes_panel.grid(row=1, column=3, sticky='nsew', padx=(1, 0))
        self.update_rail()
        right = tk.Frame(self.reader, bg=PAPER)
        right.grid(row=1, column=2, sticky='nsew')
        self.workspace = right
        return left, right

    def build_navigation(self, right):
        nav = tk.Frame(right, bg=PAPER, height=44, padx=10)
        nav.pack(fill='x')
        nav.pack_propagate(False)
        label(nav, ICONS['file'], ('Segoe MDL2 Assets', -18)).pack(side='left', padx=(6, 10))
        self.copy_text_button = ttk.Button(nav, text='Copiar texto', command=self.copy_text,
                                           state='disabled')
        self.nav = nav
        nav.bind('<Configure>', self.fit_navigation)
        self.ocr_button = action(nav, 'OCR da página', self.start_ocr, state='disabled')
        self.ocr_button.pack(side='right', padx=3)
        copy_frame = self.copy_frame = tk.Frame(nav, bg=PAPER)
        copy_frame.pack(side='right')
        icon(copy_frame, 'copy', 'Copiar ID e página', self.copy, 16).pack(side='left')
        action(copy_frame, 'Copiar ID/pág.', self.copy, padx=4).pack(side='left')
        self.piece_id = label(nav)
        self.title_font = tkfont.Font(family='Segoe UI', size=-17, weight='bold')
        self.title = label(nav, font=self.title_font)
        self.title.pack(side='left')
        self.piece_id.pack(side='left', padx=(12, 4))
        self.status = label(right, font=('Segoe UI', -13))
        self.status.config(fg=BRICK, padx=10, pady=4)
        self.footer_font = tkfont.Font(family='Segoe UI', size=-15)
        self.footer = tk.Frame(right, bg=STRIP, height=49)
        self.footer.pack(side='bottom', fill='x')
        self.footer.pack_propagate(False)
        controls = tk.Frame(self.footer, bg=STRIP)
        controls.pack(expand=True)
        icon(controls, 'back', 'Página anterior da peça', lambda: self.move(-1), 15).pack(side='left')
        label(controls, 'Peça', self.footer_font).pack(side='left', padx=(6, 8))
        self.local_input = ttk.Spinbox(controls, from_=1, to=1, width=5, justify='center',
                                       font=self.footer_font, textvariable=self.pageno, command=self.jump)
        self.local_input.pack(side='left', ipady=2)
        self.local_input.bind('<Return>', self.jump)
        self.count = label(controls, font=self.footer_font)
        self.count.pack(side='left', padx=(8, 6))
        icon(controls, 'next', 'Próxima página da peça', lambda: self.move(1), 15).pack(side='left')
        divider(controls)
        label(controls, 'PDF', self.footer_font).pack(side='left', padx=(9, 8))
        self.global_input = ttk.Spinbox(controls, from_=1, to=1, width=6, justify='center',
                                        font=self.footer_font, textvariable=self.pdf_number, command=self.jump_pdf)
        self.global_input.pack(side='left', ipady=2)
        self.global_input.bind('<Return>', self.jump_pdf)
        self.pdf_count = label(controls, font=self.footer_font)
        self.pdf_count.pack(side='left', padx=(8, 0))

    def fit_navigation(self, _=None):
        available = self.nav.winfo_width()
        actions = ((self.copy_text_button, available >= 640 and self.text_page is not None),
                   (self.ocr_button, available >= 710), (self.copy_frame, available >= 490))
        for button, visible in actions:
            if visible:
                button.pack(side='right', padx=3, before=self.title)
            else:
                button.pack_forget()
        if self.g:
            space = available - self.piece_id.winfo_reqwidth() - 83
            space -= sum(widget.winfo_reqwidth() + 6 for widget, on in actions if on)
            name = ('Nova • ' if self.g['id'] in self.new_ids else '') + self.g['name']
            if self.title_font.measure(name) > space:
                length = min(len(name), max(1, space // 4))
                while length > 1 and self.title_font.measure(name[:length] + '…') > space:
                    length -= 1
                name = name[:length].rstrip() + '…'
            self.title.config(text=name)

    def open_tools(self):
        self.tools_menu.tk_popup(self.tools_button.winfo_rootx(),
                                 self.tools_button.winfo_rooty() + self.tools_button.winfo_height())

    def switch_hand(self):
        self.stop_drag()
        self.hand_mode.set(not self.hand_mode.get())
        self.update_cursor()

    def update_rail(self):
        for name, active in [('pieces', self.pieces.winfo_manager()),
                             ('hand', self.hand_mode.get()), ('notes', self.notes_panel.winfo_manager())]:
            self.rail_buttons[name].config(bg=BRICK if active else STRIP, fg='white' if active else INK,
                                          activebackground='#73281b' if active else HOVER,
                                          activeforeground='white' if active else INK)

    def toggle_piece_shortcut(self, _):
        if self.reader.winfo_ismapped():
            self.toggle_pieces()
            return 'break'

    def toggle_note_shortcut(self, _):
        if self.reader.winfo_ismapped():
            self.toggle_notes()
            return 'break'

    def toggle_pieces(self):
        self.stop_auto_scroll()
        if self.pieces.winfo_manager():
            self.pieces.grid_remove()
            self.canvas.focus_set()
        else:
            if self.reader.winfo_width() < 1350:
                self.notes_panel.grid_remove()
            self.pieces.grid(row=1, column=1, sticky='nsew', padx=(1, 1))
            selection = self.tree.selection()
            if selection:
                self.tree.see(selection[0])
        self.update_rail()

    def toggle_notes(self):
        if self.notes_panel.winfo_manager():
            self.notes_panel.grid_remove()
            self.canvas.focus_set()
            self.update_rail()
        else:
            self.show_notes()

    def adapt_reader(self, event):
        if event.widget is not self.reader:
            return
        width = event.width
        if width < 1350 and self.pieces.winfo_manager() and self.notes_panel.winfo_manager():
            self.pieces.grid_remove()
            self.update_rail()
        self.notes_panel.configure(width=max(282, min(450, round(width * .285))))
        wide = width >= 1400
        self.notes_panel.set_wide(wide, event.height)
        self.nav.configure(height=50 if wide else 44)
        self.footer.configure(height=56 if wide else 49)
        self.footer_font.configure(size=-18 if wide else -15)
        self.rail.configure(width=66 if wide else 56)
        self.header.configure(height=53 if wide else 48)
        for button in self.rail_buttons.values():
            button.configure(font=('Segoe MDL2 Assets', -23 if wide else -20))
        self.pieces.configure(width=max(335, min(490, round(width * .34))))
        if width < 1080:
            self.today.pack_forget()
        elif not self.today.winfo_manager():
            self.today.pack(side='right', after=self.tools_button, padx=12)
        if width < 1010:
            self.search_action.pack_forget()
        elif not self.search_action.winfo_manager():
            self.search_action.pack(side='left')

    def fit_case_title(self, _=None):
        available = max(0, self.case_label.winfo_width() - 6)
        title = self.process_title
        if self.case_font.measure(title) > available:
            length = min(len(title), available // 4)
            while length and self.case_font.measure(title[:length] + '…') > available:
                length -= 1
            title = title[:length] + '…'
        if title != self.file_title.get():
            self.file_title.set(title)

    def jump_pdf_to(self, number):
        if self.doc:
            target = max(1, min(number, len(self.doc))) - 1
            if self.g and target in self.g['pages']:
                self.go_to(self.g['pages'].index(target))
            else:
                self.show_pdf_page(target)

    def jump_pdf(self, _=None):
        try:
            self.jump_pdf_to(int(self.pdf_number.get()))
        except ValueError:
            self.pdf_number.set(str(self.g['pages'][self.pos] + 1))
        return 'break'

    def change_zoom(self, _=None):
        value = self.percent.get().strip().rstrip('%')
        if value == 'Ajustar':
            self.fit_width()
        else:
            try:
                self.set_zoom(float(value.replace(',', '.')) / 100)
            except ValueError:
                self.percent.set(f'{self.zoom:.0%}')
        self.canvas.focus_set()
        return 'break'

    def set_zoom(self, zoom):
        self.auto_fit = False
        self.apply_zoom(zoom)

    def apply_zoom(self, zoom):
        zoom = max(.3, min(3, zoom))
        self.percent.set(f'{zoom:.0%}')
        if self.zoom != zoom:
            self.zoom = zoom
            if self.g:
                # Keep the current line in view when a side panel changes the page width.
                fraction = (self.canvas.canvasy(0) + 12 - self.tops[self.pos]) / self.sizes[self.pos][1]
                self.build_layout(self.pos)
                if fraction > 0:
                    y = self.tops[self.pos] - 12 + round(self.sizes[self.pos][1] * fraction)
                    self.canvas.yview_moveto(y / self.scroll_height())

    def fit_width(self):
        self.auto_fit = True
        if self.g and self.canvas.winfo_width() > 1:
            width = self.doc[self.g['pages'][self.pos]].rect.width
            self.apply_zoom(self.canvas.winfo_width() * .834 / width)

    def tell(self, text):
        self.status.config(text=text)
        self.status.pack(before=self.footer, side='bottom', fill='x')
        if self.message_job is not None:
            self.r.after_cancel(self.message_job)
        self.message_job = self.r.after(5500, self.hide_message)

    def hide_message(self):
        if self.message_job is not None:
            self.r.after_cancel(self.message_job)
        self.message_job = None
        self.status.pack_forget()


    def show_library(self):
        if not self.confirm_notes():
            return
        self.stop_auto_scroll()
        self.save_reading_position()
        if self.content_search:
            self.content_search.hide()
        self.reader.pack_forget()
        self.library_home.pack(fill='both', expand=True)
        try:
            if self.library is None:
                data = Path(os.environ['LOCALAPPDATA']) / 'PJe Offline'
                self.library = LocalLibrary(data / 'Biblioteca')
            self.library_home.refresh(self.library)
        except (OSError, sqlite3.Error) as error:
            self.library_home.feedback.config(text=f'Não foi possível abrir a biblioteca. {error}')

    def show_reader(self):
        self.library_home.pack_forget()
        self.reader.pack(fill='both', expand=True)
        self.today.configure(text=datetime.now().strftime('%d/%m/%Y'))
        self.r.update_idletasks()
        if self.g:
            self.canvas.focus_set()

    def save_reading_position(self):
        if self.position_job is not None:
            self.r.after_cancel(self.position_job)
            self.position_job = None
        if self.pending_position is not None:
            key, page = self.pending_position
            try:
                self.library.save_position(key, page)
            except sqlite3.Error:
                self.tell('Não foi possível salvar a posição de leitura.')
            else:
                self.pending_position = None

    def toggle_hand(self, event):
        if event.widget.winfo_class() not in ('TEntry', 'Entry', 'Text', 'TCombobox', 'TSpinbox'):
            self.stop_drag()
            self.hand_mode.set(not self.hand_mode.get())
            self.update_cursor()
            return 'break'

    def update_cursor(self):
        cursor = 'xterm' if self.g else ''
        if self.auto_target is self.canvas or self.dragging:
            cursor = 'fleur'
        elif self.hand_mode.get():
            cursor = 'hand2'
        self.canvas.configure(cursor=cursor)

    def start_drag(self, event):
        if self.auto_anchor is not None:
            self.stop_auto_scroll()
        elif self.g and self.hand_mode.get():
            self.canvas.scan_mark(event.x, event.y)
            self.dragging = True
            self.update_cursor()
        elif self.g:
            self.start_text_selection(event)

    def drag(self, event):
        if self.dragging:
            self.canvas.scan_dragto(event.x, event.y, gain=1)
        elif self.selecting_text:
            index = self.word_at(event)
            if index != self.text_end:
                self.text_end = index
                self.draw_text_selection()

    def stop_drag(self, _=None):
        self.selecting_text = False
        if self.dragging:
            self.dragging = False
            self.update_cursor()

    def page_left(self, index):
        width = max(self.canvas.winfo_width(), self.layout_width)
        return (width - self.sizes[index][0]) / 2

    def clear_text_selection(self):
        self.selecting_text = False
        self.text_page = None
        self.text_words = []
        self.canvas.delete('text_selection')
        self.copy_text_button.state(['disabled'])
        if self.copy_text_button.winfo_manager():
            self.fit_navigation()

    def start_text_selection(self, event):
        self.clear_text_selection()
        self.canvas.focus_set()
        y = self.canvas.canvasy(event.y)
        index = bisect_right(self.tops, y) - 1
        if index < 0 or y >= self.tops[index] + self.sizes[index][1]:
            return
        number = self.g['pages'][index]
        zoom = pymupdf.Matrix(self.zoom, self.zoom)
        if number in self.ocr_pages:
            self.text_words = [(rect * zoom, word, line)
                               for rect, word, line in self.ocr_pages[number]]
        else:
            page = self.doc[number]
            transform = page.rotation_matrix * zoom
            self.text_words = [
                (pymupdf.Rect(word[:4]) * transform, word[4], tuple(word[5:7]))
                for word in page.get_text('words', sort=True)
            ]
        if not self.text_words:
            return
        self.text_page = index
        nearest = self.word_at(event)
        rect = self.text_words[nearest][0]
        pointer = pymupdf.Point(self.canvas.canvasx(event.x) - self.page_left(index),
                             y - self.tops[index])
        if pointer not in rect + (-4, -4, 4, 4):
            self.clear_text_selection()
            return
        self.text_anchor = self.text_end = nearest
        self.selecting_text = True
        self.copy_text_button.state(['!disabled'])
        self.fit_navigation()
        self.draw_text_selection()

    def word_at(self, event):
        index = self.text_page
        x = self.canvas.canvasx(event.x) - self.page_left(index)
        y = self.canvas.canvasy(event.y) - self.tops[index]
        return min(range(len(self.text_words)), key=lambda i: self.word_distance(i, x, y))

    def word_distance(self, index, x, y):
        rect = self.text_words[index][0]
        return (max(rect.y0 - y, y - rect.y1, 0),
                max(rect.x0 - x, x - rect.x1, 0),
                abs(y - (rect.y0 + rect.y1) / 2))

    def selected_words(self):
        start, end = sorted((self.text_anchor, self.text_end))
        return self.text_words[start:end + 1]

    def draw_text_selection(self):
        self.canvas.delete('text_selection')
        index = self.text_page
        if index is None or index not in self.tiles:
            return
        x, y = self.page_left(index), self.tops[index]
        for rect, _, _ in self.selected_words():
            self.canvas.create_rectangle(x + rect.x0, y + rect.y0, x + rect.x1, y + rect.y1,
                                         fill='#77b8ff', stipple='gray25', outline='',
                                         tags='text_selection')

    def copy_text(self, _=None):
        if self.text_page is not None:
            text = []
            previous_line = None
            for _, word, line in self.selected_words():
                if text:
                    text.append(' ' if line == previous_line else '\n')
                text.append(word)
                previous_line = line
            self.r.clipboard_clear()
            self.r.clipboard_append(''.join(text))
            return 'break'

    def start_ocr(self):
        if not self.g or self.ocr_running:
            return
        document = self.doc
        number = self.g['pages'][self.pos]
        self.stop_auto_scroll()
        page = document[number]
        scale = min(2.5, 3800 / max(page.rect.width, page.rect.height))
        try:
            png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes('png')
        except (RuntimeError, ValueError):
            messagebox.showerror('OCR', 'Não foi possível preparar a página para o OCR.', parent=self.r)
            return
        self.ocr_running = True
        self.update_ocr_button()
        results = Queue()

        def recognize():
            try:
                results.put((recognize_image(png, scale), None))
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                results.put((None, error))

        Thread(target=recognize, daemon=True).start()
        self.r.after(50, self.finish_ocr, results, document, number)

    def finish_ocr(self, results, document, number):
        try:
            words, error = results.get_nowait()
        except Empty:
            self.r.after(50, self.finish_ocr, results, document, number)
            return
        self.ocr_running = False
        if self.doc is not document:
            self.update_ocr_button()
            return
        if error:
            self.update_ocr_button()
            detail = str(error) if isinstance(error, RuntimeError) else 'Falha ao executar o OCR do Windows.'
            messagebox.showerror('OCR', detail, parent=self.r)
            return
        if self.text_page is not None and self.g['pages'][self.text_page] == number:
            self.clear_text_selection()
        try:
            self.get_page_records().save_ocr(number, words)
            unsaved = ''
        except (OSError, sqlite3.Error):
            unsaved = ' Não foi possível salvar o resultado para a próxima sessão.'
        if words:
            self.ocr_pages[number] = words
            self.tell(f'OCR pronto na página {number + 1} do PDF. '
                                    f'Desative a Mão e selecione o texto.{unsaved}')
        else:
            self.ocr_pages.pop(number, None)
            self.tell(f'O OCR não encontrou texto na página {number + 1} do PDF.')
        self.update_ocr_button()

    def update_ocr_button(self):
        if self.ocr_running:
            self.ocr_button.configure(text='Reconhecendo…', state='disabled')
        elif self.g:
            number = self.g['pages'][self.pos]
            label = 'Refazer OCR' if number in self.ocr_pages else 'OCR da página'
            self.ocr_button.configure(text=label, state='normal')
        else:
            self.ocr_button.configure(text='OCR da página', state='disabled')
        self.tools_menu.entryconfigure(self.ocr_menu_index, label=self.ocr_button.cget('text'),
                                       state=self.ocr_button.cget('state'))

    def toggle_auto_scroll(self, event):
        if self.auto_anchor is not None:
            self.stop_auto_scroll()
        elif (event.widget is self.canvas and self.g
              or event.widget is self.tree and self.tree.get_children()):
            self.stop_drag()
            self.auto_target = event.widget
            self.auto_target.focus_set()
            self.auto_anchor = event.x, event.y
            self.auto_row_offset = 0.0
            if self.auto_target is self.canvas:
                self.auto_marker = self.canvas.create_oval(
                    0, 0, 0, 0, fill='#faf9f5', outline='#45423d', width=2,
                )
            else:
                self.tree.configure(cursor='fleur')
            self.update_cursor()
            self.auto_scroll()
        return 'break'

    def auto_scroll(self):
        x, y = self.auto_anchor
        target = self.auto_target
        dx = self.auto_speed(target.winfo_pointerx() - target.winfo_rootx() - x)
        dy = self.auto_speed(target.winfo_pointery() - target.winfo_rooty() - y)
        if target is self.canvas:
            if dx:
                target.xview_scroll(dx, 'units')
            if dy:
                target.yview_scroll(dy, 'units')
            cx, cy = target.canvasx(x), target.canvasy(y)
            target.coords(self.auto_marker, cx - 9, cy - 9, cx + 9, cy + 9)
            target.tag_raise(self.auto_marker)
        else:
            if dx:
                first, last = target.xview()
                target.xview_moveto(first + dx * (last - first) / target.winfo_width())
            self.auto_row_offset += dy / 20
            rows = int(self.auto_row_offset)
            if rows:
                target.yview_scroll(rows, 'units')
                self.auto_row_offset -= rows
        self.auto_job = self.r.after(16, self.auto_scroll)

    @staticmethod
    def auto_speed(distance):
        speed = min(80, round(max(0, abs(distance) - 12) ** 1.4 / 25))
        return speed if distance > 0 else -speed

    def stop_auto_scroll(self, _=None):
        if self.auto_anchor is not None:
            self.r.after_cancel(self.auto_job)
            if self.auto_marker is not None:
                self.canvas.delete(self.auto_marker)
            self.tree.configure(cursor='')
            self.auto_anchor = self.auto_marker = self.auto_job = self.auto_target = None
            self.update_cursor()

    def stop_scroll_on_exit(self, event):
        if event.widget is self.auto_target:
            self.stop_auto_scroll()

    def wheel(self, event):
        self.stop_auto_scroll()
        pixels = round(-event.delta * 100 / 120)
        self.canvas.yview_scroll(pixels, 'units')
        return 'break'

    def horizontal_scroll(self, scrollbar, first, last):
        scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            scrollbar.pack_forget()
        elif not scrollbar.winfo_manager():
            scrollbar.pack(side='bottom', fill='x', before=self.canvas)

    def on_scroll(self, scrollbar, first, last):
        scrollbar.set(first, last)
        self.schedule_refresh()

    def resize(self, event):
        if self.auto_fit and self.g and event.width > 1:
            if self.fit_job is not None:
                self.r.after_cancel(self.fit_job)
            self.fit_job = self.r.after(85, self.fit_after_resize)
        self.set_scroll_region()
        self.schedule_refresh()

    def fit_after_resize(self):
        self.fit_job = None
        if self.auto_fit and self.g and self.reader.winfo_ismapped():
            self.fit_width()

    def set_scroll_region(self):
        self.canvas.configure(scrollregion=(
            0, 0, max(self.canvas.winfo_width(), self.layout_width),
            self.scroll_height(),
        ))

    def scroll_height(self):
        if not self.tops:
            return self.layout_height
        return max(self.layout_height, self.tops[-1] - 12 + self.canvas.winfo_height())

    def open(self):
        self.import_document()

    def import_document(self, previous=None):
        title = 'Selecione a nova exportação integral' if previous else 'Importar PDF'
        path = filedialog.askopenfilename(title=title, filetypes=[('PDF', '*.pdf')], parent=self.r)
        if not path:
            return
        if self.library is None:
            self.show_library()
            if self.library is None:
                return
        if not self.confirm_notes():
            return
        self.stop_auto_scroll()
        self.save_reading_position()
        self.set_loading('Preparando a importação…')
        prepared = None

        def review(base, pdf):
            nonlocal prepared
            self.set_loading('Comparando peças e marcações…')
            prepared = index(pdf)
            groups, _ = prepared
            with pymupdf.open(self.library.pdf(base.key)) as old:
                old_number = case_identity(base.title, old)
                number = case_identity(Path(path).stem, pdf)
                if number and old_number and number != old_number:
                    raise ValueError('Os números dos processos são diferentes. Confira a exportação.')
                if self.library_key == base.key:
                    old_groups = self.base_groups
                else:
                    old_groups, _ = index(old)
                store = self.records_for(base.key)
                comparison = compare_editions(old, old_groups, pdf, groups, store,
                                              self.library.position(base.key))
            if not comparison.common and not (number and number == old_number):
                raise ValueError('Não foi possível confirmar o processo por número ou por IDs comuns. '
                                 'Use Importar PDF para guardar o arquivo separadamente.')
            choice = UpdateDialog(self.r, base, Path(path).name, groups, comparison).result
            return comparison if choice is True else choice

        try:
            entry = self.library.import_pdf(path, previous=previous, review=review)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            self.finish_loading()
            messagebox.showerror('Erro ao importar PDF', str(error), parent=self.r)
            return
        if entry is None:
            self.finish_loading()
            return
        if previous and prepared is None:
            messagebox.showinfo('Arquivo já importado',
                                f'Este PDF já está na biblioteca. Abrindo a versão {entry.revision}.',
                                parent=self.r)
        self.open_library_entry(entry, prepared=prepared, confirmed=True)

    def set_loading(self, text):
        self.library_home.feedback.config(text=text)
        if self.reader.winfo_ismapped():
            self.tell(text)
        self.r.update_idletasks()

    def finish_loading(self):
        self.hide_message()
        if self.library and self.library_home.winfo_ismapped():
            self.library_home.refresh(self.library)
        if self.doc is not None:
            self.update_document_status()

    def open_library_entry(self, entry, *, prepared=None, confirmed=False):
        if entry.key == self.library_key and self.doc is not None:
            self.hide_message()
            self.update_document_status()
            self.show_reader()
            return
        if not confirmed and not self.confirm_notes():
            self.finish_loading()
            return
        self.set_loading('Abrindo PDF…' if prepared else 'Indexando PDF…')
        doc = None
        try:
            doc = pymupdf.open(self.library.pdf(entry.key))
            groups, issues = prepared if prepared is not None else index(doc)
            resume = max(0, min(self.library.position(entry.key), len(doc) - 1))
            self.library.mark_opened(entry.key)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            if doc is not None:
                doc.close()
            self.finish_loading()
            messagebox.showerror('Erro ao abrir PDF', str(error), parent=self.r)
            return
        self.save_reading_position()
        if self.doc is not None:
            self.doc.close()
        self.doc = doc
        self.library_key = entry.key
        self.current_entry = entry
        self.new_ids = set(entry.new_ids)
        self.only_new.set(False)
        self.new_filter.pack_forget()
        if self.new_ids:
            self.new_filter.configure(text=f'Somente peças novas ({len(self.new_ids)})')
            self.new_filter.pack(anchor='w', before=self.piece_listing, pady=(0, 5))
        self.process_title = entry.case_number or entry.title
        if entry.revision > 1:
            self.process_title += f'  •  v{entry.revision}'
        self.fit_case_title()
        self.auto_fit = True
        self.notes_panel.attach(None)
        self.notes_unavailable = False
        self.hide_message()
        self.page_records = None
        if self.content_search:
            self.content_search.reset()
        self.base_groups = groups
        self.g = None
        self.index_alerts = len(issues)
        self.load_saved_work()
        self.update_document_status()
        self.show_reader()
        self.show_pdf_page(resume)
        if prepared and self.new_ids:
            if not self.pieces.winfo_manager():
                self.toggle_pieces()
            self.tell(f'Versão {entry.revision} • {entry.new_label}. '
                      'Use Somente peças novas para conferir.')

    def load_saved_work(self):
        self.ocr_pages = {}
        self.groups = self.base_groups
        self.division_history = []
        self.skipped_corrections = 0
        try:
            store = self.get_page_records()
            self.ocr_pages = store.ocr()
            saved = store.corrections(self.library_key)
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao recuperar OCR e correções', str(error), parent=self.r)
            return
        for ident, _, _, pieces, _ in saved:
            groups = corrected_groups(self.groups, pieces)
            if groups is None:
                self.skipped_corrections += 1
            else:
                self.groups = groups
                self.division_history.append((ident, pieces))

    def reload_saved_work(self, pages=None):
        if self.doc is None:
            return
        page = self.g['pages'][self.pos]
        if pages and not pages[0] <= page <= pages[-1]:
            page = pages[0]
        self.load_saved_work()
        position, group = self.find_pdf_page(page)
        self.show_corrected_group(group, position)
        self.update_ocr_button()

    def show_history(self):
        self.stop_auto_scroll()
        document = self.library_key if self.reader.winfo_ismapped() else None
        try:
            titles = {entry.key: entry.case_number or entry.title
                      for entry in self.library.entries()} if self.library else {}
            HistoryDialog(self, self.records_for(document or ''), document, titles)
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao abrir histórico', str(error), parent=self.r)

    def document_status(self):
        status = (f'{len(self.doc)} páginas • {len(self.groups)} blocos • '
                  f'{self.index_alerts} alertas na leitura automática')
        if self.division_history:
            status += f' • {len(self.division_history)} correções de divisão'
        if self.skipped_corrections:
            status += f' • {self.skipped_corrections} correções salvas sem correspondência'
        if self.current_entry and self.current_entry.revision > 1:
            entry = self.current_entry
            status += (f'\nVersão {entry.revision} • {entry.new_label} • '
                       f'{len(entry.missing)} IDs ausentes em relação à versão anterior')
            if entry.pending:
                pages = ', '.join(str(page + 1) for page in entry.pending[:30])
                if len(entry.pending) > 30:
                    pages += '…'
                status += f'\nMarcações para conferir na versão {entry.revision - 1}, páginas {pages}.'
        return status

    def update_document_status(self):
        if self.index_alerts or self.division_history or self.skipped_corrections:
            self.tell(self.document_status().splitlines()[0])

    def show_content_search(self, _=None):
        if self.doc is not None and self.reader.winfo_ismapped():
            self.stop_auto_scroll()
            if self.content_search is None:
                self.content_search = ContentSearch(self)
            self.content_search.show()
            return 'break'

    def show_pdf_page(self, number):
        position, group = self.find_pdf_page(number)
        if group['id'] not in self.new_ids:
            self.only_new.set(False)
        self.g = group
        if self.q.get():
            self.q.set('')
        else:
            self.populate()
        self.build_layout(position)
        self.canvas.focus_set()

    def find_pdf_page(self, number):
        for group in self.groups:
            if number in group['pages']:
                return group['pages'].index(number), group

    def records_for(self, key):
        data = Path(os.environ['LOCALAPPDATA']) / 'PJe Offline'
        return PageRecords(data / 'anotacoes.sqlite3', key)

    def get_page_records(self):
        if self.page_records is None:
            self.page_records = self.records_for(self.library_key)
        return self.page_records

    def confirm_notes(self):
        return self.notes_panel.confirm()

    def save_current_note(self, _=None):
        if self.reader.winfo_ismapped() and self.notes_panel.winfo_ismapped() and self.g:
            return self.notes_panel.save()

    def load_page_note(self):
        if not self.notes_panel.winfo_manager() or self.notes_unavailable:
            return
        try:
            if self.notes_panel.store is None:
                self.notes_panel.attach(self.get_page_records())
            self.notes_panel.load(self.g['pages'][self.pos])
        except (OSError, sqlite3.Error) as error:
            self.notes_unavailable = True
            self.notes_panel.grid_remove()
            self.update_rail()
            messagebox.showerror('Erro ao abrir anotações', str(error), parent=self.r)

    def show_notes(self):
        if not self.g:
            return
        self.stop_auto_scroll()
        if self.reader.winfo_width() < 1350:
            self.pieces.grid_remove()
        self.notes_panel.grid(row=1, column=3, sticky='nsew', padx=(1, 0))
        self.notes_unavailable = False
        self.load_page_note()
        self.update_rail()
        if self.notes_panel.winfo_manager():
            self.notes_panel.editor.focus_set()

    def show_favorites(self):
        if not self.g:
            return
        self.stop_auto_scroll()
        try:
            FavoritesDialog(self, self.get_page_records(), self.g['pages'][self.pos])
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao abrir favoritos', str(error), parent=self.r)

    def close(self):
        if self.confirm_notes():
            self.save_reading_position()
            if self.doc is not None:
                self.doc.close()
            self.r.destroy()

    def editable_group_index(self):
        if self.g and self.g['id'] != 'Índice':
            return next(i for i, group in enumerate(self.groups) if group is self.g)
        return None

    def merge_bounds(self, delta):
        index = self.editable_group_index()
        if index is None:
            return None
        other = index + delta
        if 0 <= other < len(self.groups) and self.groups[other]['id'] != 'Índice':
            return min(index, other), max(index, other)
        return None

    def update_correction_menu(self):
        editable = self.editable_group_index() is not None
        for item, enabled in enumerate((
            editable and self.pos > 0, self.merge_bounds(-1), self.merge_bounds(1), editable,
        )):
            self.correction_menu.entryconfigure(item, state='normal' if enabled else 'disabled')
        self.correction_menu.entryconfigure(5, state='normal' if self.division_history else 'disabled')

    def ask_piece_id(self, prompt, initial=''):
        ident = simpledialog.askstring('Corrigir divisões', prompt,
                                       initialvalue=initial, parent=self.r)
        if ident is None:
            return None
        ident = ident.strip()
        if not re.fullmatch(r'[0-9]+', ident):
            messagebox.showerror('ID inválido', 'Digite o ID numérico da peça.', parent=self.r)
            return None
        return ident

    def split_group(self):
        index = self.editable_group_index()
        if index is None or self.pos == 0:
            return
        position = self.pos
        ident = self.ask_piece_id(f'Qual é o ID da nova peça a partir da página local {position + 1}?')
        if ident is None:
            return
        first = dict(self.g, pages=self.g['pages'][:position], numbers=self.g['numbers'][:position])
        second = self.group_with_id(self.g['pages'][position:], ident)
        self.apply_division('Divisão', [first, second])

    def group_with_id(self, pages, ident):
        known = next((group for group in self.groups if group['id'] == ident), None)
        return dict(id=ident, name=known['name'] if known else 'Documento',
                    date=known['date'] if known else '', pages=pages, numbers=[None] * len(pages))

    def edit_group_id(self):
        index = self.editable_group_index()
        if index is None:
            return
        ident = self.ask_piece_id('Qual é o ID correto desta peça?', self.g['id'])
        if ident is not None and ident != self.g['id']:
            self.apply_division('Troca de ID', [self.group_with_id(self.g['pages'], ident)])

    def merge_group(self, delta):
        bounds = self.merge_bounds(delta)
        if bounds is None:
            return
        start, end = bounds
        first, second = self.groups[start:end + 1]
        default_id = first['id'] if first['id'].isascii() and first['id'].isdigit() else second['id']
        ident = self.ask_piece_id(
            f'Unir as peças das páginas {first["pages"][0] + 1} a {second["pages"][-1] + 1} '
            'do PDF. Qual ID deve ficar?', default_id,
        )
        if ident is None:
            return
        pages = first['pages'] + second['pages']
        self.apply_division('União', [self.group_with_id(pages, ident)])

    def apply_division(self, kind, replacements):
        try:
            self.get_page_records().add_correction(kind, replacements)
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao salvar a correção', str(error), parent=self.r)
            return
        self.reload_saved_work()

    def undo_division(self):
        if self.division_history:
            ident, pieces = self.division_history[-1]
            try:
                self.get_page_records().forget((), [ident])
            except (OSError, sqlite3.Error) as error:
                messagebox.showerror('Erro ao desfazer a correção', str(error), parent=self.r)
                return
            self.reload_saved_work(pieces[0]['pages'] + pieces[-1]['pages'])

    def show_corrected_group(self, selected, position):
        if self.content_search:
            self.content_search.reset()
        self.g = selected
        if selected['id'] not in self.new_ids:
            self.only_new.set(False)
        self.q.set('')
        self.build_layout(position)
        self.update_document_status()

    def size_columns(self, _=None):
        for column, width in [('date', 83), ('n', 42), ('id', self.id_width)]:
            self.tree.column(column, width=width)
        self.tree.column('#0', width=107)

    def populate(self):
        self.tree.delete(*self.tree.get_children())
        grouped = self.group_by_date.get()
        self.tree.configure(show='tree headings' if grouped else 'headings',
                            displaycolumns=('n', 'id', 'document') if grouped else '#all')
        query = self.q.get().casefold()
        title_width = 265
        id_width = 88
        for i, group in ordered_groups(self.groups, self.order.get()):
            is_new = group['id'] in self.new_ids
            if self.only_new.get() and not is_new:
                continue
            searchable = ' '.join((group['id'], group['name'], group['date']))
            if query in searchable.casefold():
                date = group['date'][:10]
                parent = ''
                if grouped and group['id'] != 'Índice':
                    parent = f'date:{date}'
                    if not self.tree.exists(parent):
                        self.tree.insert('', 'end', iid=parent, text=date or 'Sem data', open=True)
                display_name = ('Nova • ' if is_new else '') + group['name']
                title_width = max(title_width, self.tree_font.measure(display_name) + 16)
                id_width = max(id_width, self.tree_font.measure(group['id']) + 16)
                self.tree.insert(parent, 'end', iid=str(i),
                                 values=(date, len(group['pages']), group['id'], display_name),
                                 tags=('new',) if is_new else ())
                if group is self.g:
                    self.tree.selection_set(str(i))
                    self.tree.see(str(i))
        self.id_width = id_width
        self.size_columns()
        self.tree.column('document', width=title_width)

    def select(self, *_):
        selected = self.tree.selection()
        if selected and selected[0].isdigit():
            group = self.groups[int(selected[0])]
            if group is not self.g:
                self.g = group
                self.build_layout(0)

    def build_layout(self, position):
        self.canvas.delete('all')
        self.clear_text_selection()
        self.update_cursor()
        self.tiles.clear()
        if self.auto_fit and self.canvas.winfo_width() > 1:
            natural_width = self.doc[self.g['pages'][position]].rect.width
            self.zoom = max(.3, min(3, self.canvas.winfo_width() * .834 / natural_width))
        self.percent.set(f'{self.zoom:.0%}')
        self.tops = []
        self.sizes = []
        top = 12
        for number in self.g['pages']:
            page = self.doc[number]
            bounds = (page.rect * pymupdf.Matrix(self.zoom, self.zoom)).irect
            self.tops.append(top)
            self.sizes.append((bounds.width, bounds.height))
            top += bounds.height + 16
        self.layout_width = max(width for width, _ in self.sizes) + 24
        # Reserve space below the last page so even a short final page can
        # be aligned with the reading position for a direct jump.
        self.layout_height = top
        self.set_scroll_region()
        self.canvas.xview_moveto(0)
        group = self.g
        self.piece_id.config(text=f"ID {group['id']}" if group['id'] != 'Índice' else '')
        self.fit_navigation()
        self.local_input.configure(to=len(self.tops))
        self.global_input.configure(to=len(self.doc))
        self.pdf_count.config(text=f'de {len(self.doc):,}'.replace(',', '.'))
        self.go_to(position)

    def go_to(self, position):
        self.stop_auto_scroll()
        self.stop_drag()
        position = max(0, min(len(self.tops) - 1, position))
        self.set_position(position)
        self.canvas.yview_moveto(max(0, self.tops[position] - 12) / self.scroll_height())
        self.schedule_refresh()

    def set_position(self, position):
        self.pos = position
        if self.library_key is not None:
            self.pending_position = self.library_key, self.g['pages'][position]
            if self.position_job is not None:
                self.r.after_cancel(self.position_job)
            self.position_job = self.r.after(450, self.save_reading_position)
        self.update_ocr_button()
        self.pageno.set(str(position + 1))
        pdf_page = self.g['pages'][position] + 1
        self.count.config(text=f'de {len(self.tops)}')
        self.pdf_number.set(str(pdf_page))
        self.load_page_note()

    def schedule_refresh(self):
        if self.g and self.refresh_job is None:
            self.refresh_job = self.r.after_idle(self.refresh_pages)

    def refresh_pages(self):
        self.refresh_job = None
        if not self.g or not self.tops:
            return
        top = max(0, self.canvas.canvasy(0))
        height = self.canvas.winfo_height()
        bottom = top + height
        # Follow the page at the reading line near the top of the viewport.
        position = max(0, bisect_right(self.tops, top + 13) - 1)
        if position != self.pos:
            self.set_position(position)

        first = max(0, bisect_right(self.tops, top - height / 2) - 1)
        last = bisect_right(self.tops, bottom + height / 2)
        for i in self.tiles.keys() - set(range(first, last)):
            item, _ = self.tiles.pop(i)
            self.canvas.delete(item)

        width = max(self.canvas.winfo_width(), self.layout_width)
        # Recalculate priorities after every render so a fast scroll does
        # not leave work queued for pages the reader has already passed.
        pending = sorted(range(first, last),
                         key=lambda i: (abs(i - position), i))
        for i, (item, _) in self.tiles.items():
            self.canvas.coords(item, (width - self.sizes[i][0]) / 2, self.tops[i])
        for i in pending:
            if i in self.tiles:
                continue
            x = (width - self.sizes[i][0]) / 2
            try:
                page = self.doc[self.g['pages'][i]]
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(self.zoom, self.zoom),
                                         alpha=False)
                photo = tk.PhotoImage(data=pixmap.tobytes('ppm'))
                item = self.canvas.create_image(x, self.tops[i], anchor='nw', image=photo)
            except (RuntimeError, ValueError, tk.TclError):
                photo = None
                item = self.canvas.create_text(width / 2, self.tops[i] + 20,
                                               text=f'Não foi possível exibir a página {i + 1}.')
            self.tiles[i] = item, photo
            self.refresh_job = self.r.after(1, self.refresh_pages)
            break
        if self.text_page is not None:
            self.draw_text_selection()

    def move(self, delta):
        if self.g:
            self.go_to(self.pos + delta)

    def jump(self, *_):
        if self.g:
            try:
                self.go_to(int(self.pageno.get()) - 1)
            except ValueError:
                self.pageno.set(str(self.pos + 1))

    def scale(self, factor):
        self.set_zoom(self.zoom * factor)

    def copy(self):
        if self.g:self.r.clipboard_clear();self.r.clipboard_append(f"ID {self.g['id']}, pág. {self.g['numbers'][self.pos] or self.pos+1}")
    def export(self):
        if not self.g:return
        path=filedialog.asksaveasfilename(defaultextension='.pdf',initialfile=self.g['id']+'.pdf');
        if path:
            try:
                out=pymupdf.open();out.insert_pdf(self.doc,from_page=self.g['pages'][0],to_page=self.g['pages'][-1]);out.save(path);out.close()
            except Exception as e:messagebox.showerror('Erro',str(e))
if __name__=='__main__':
    # O instalador usa este nome (AppMutex) para pedir que o leitor seja fechado antes de atualizar.
    ctypes.windll.kernel32.CreateMutexW(None, False, 'PJeOffline')
    root=tk.Tk();App(root);root.mainloop()
