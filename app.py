import pymupdf, re, tkinter as tk
import base64
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import ttk, filedialog, messagebox, simpledialog
from tkinter import font as tkfont
from bisect import bisect_right
from datetime import datetime
from time import perf_counter

from library import LibraryHome, LocalLibrary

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

    def favorites(self):
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                'CREATE TABLE IF NOT EXISTS favorites ('
                'document TEXT NOT NULL, page INTEGER NOT NULL, '
                'PRIMARY KEY (document, page))'
            )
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
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute(
                'INSERT INTO notes (document, page, body) VALUES (?, ?, ?) '
                'ON CONFLICT (document, page) DO UPDATE SET body = excluded.body',
                (self.document_key, page, body),
            )

    def delete(self, page):
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute('DELETE FROM notes WHERE document = ? AND page = ?',
                             (self.document_key, page))


class NotesDialog:
    def __init__(self, app, store, page):
        self.app = app
        self.store = store
        self.notes = store.list()
        self.window = tk.Toplevel(app.r)
        self.window.title('Anotações do PDF')
        self.window.geometry('740x460')
        self.window.transient(app.r)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Escape>', self.close)
        self.window.bind('<Control-s>', self.save)

        editor = ttk.Frame(self.window, padding=8)
        editor.pack(fill='both', expand=True)
        self.title = ttk.Label(editor)
        self.title.pack(anchor='w', pady=(0, 4))
        self.text = tk.Text(editor, wrap='word', height=9)
        self.text.pack(fill='both', expand=True)
        buttons = ttk.Frame(editor)
        buttons.pack(fill='x', pady=(6, 0))
        ttk.Button(buttons, text='Salvar anotação', command=self.save).pack(side='left')
        self.delete_button = ttk.Button(buttons, text='Excluir anotação', command=self.delete)
        self.delete_button.pack(side='left', padx=6)
        ttk.Button(buttons, text='Ir à página', command=self.go_to_page).pack(side='left')
        self.status = ttk.Label(buttons)
        self.status.pack(side='left', padx=8)

        listing = ttk.Frame(self.window, padding=(8, 0, 8, 8))
        listing.pack(fill='both', expand=True)
        self.listing = ttk.Treeview(listing, columns=('page', 'preview'),
                                    show='headings', selectmode='browse', height=5)
        self.listing.heading('page', text='Pág. PDF')
        self.listing.heading('preview', text='Anotação (duplo clique para abrir)')
        self.listing.column('page', width=85, stretch=False)
        self.listing.column('preview', width=560)
        self.listing.bind('<Double-1>', self.open_note)
        self.listing.bind('<Return>', self.open_note)
        scrollbar = ttk.Scrollbar(listing, orient='vertical', command=self.listing.yview)
        self.listing.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.listing.pack(side='left', fill='both', expand=True)

        self.fill_list()
        self.load(page)
        self.window.grab_set()

    def fill_list(self):
        self.listing.delete(*self.listing.get_children())
        for page, body in sorted(self.notes.items()):
            preview = ' '.join(body.split())
            self.listing.insert('', 'end', iid=str(page),
                                values=(page + 1, preview[:150] + ('…' if len(preview) > 150 else '')))

    def load(self, page):
        self.page = page
        self.original = self.notes.get(page, '')
        _, group = self.app.find_pdf_page(page)
        self.title.config(text=f'Página {page + 1} do PDF • ID {group["id"]}')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', self.original)
        self.delete_button.configure(state='normal' if self.original else 'disabled')
        self.status.config(text='')
        if self.listing.exists(str(page)):
            self.listing.selection_set(str(page))
            self.listing.see(str(page))
        self.text.focus_set()

    def draft(self):
        return self.text.get('1.0', 'end-1c')

    def can_leave(self):
        return self.draft() == self.original or messagebox.askyesno(
            'Anotação sem salvar', 'Descartar as alterações desta anotação?', parent=self.window,
        )

    def open_note(self, event):
        selection = self.listing.selection()
        row = self.listing.identify_row(event.y) if event.type == tk.EventType.ButtonPress else (
            selection[0] if selection else ''
        )
        if row and int(row) != self.page and self.can_leave():
            self.load(int(row))
        return 'break'

    def save(self, _=None):
        body = self.draft()
        if not body.strip():
            self.status.config(text='Digite uma anotação ou use Excluir anotação.')
            return 'break'
        try:
            self.store.save(self.page, body)
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao salvar', str(error), parent=self.window)
            return 'break'
        self.notes[self.page] = body
        self.fill_list()
        self.load(self.page)
        self.status.config(text='Anotação salva.')
        return 'break'

    def delete(self):
        if not messagebox.askyesno('Excluir anotação', 'Excluir a anotação desta página?',
                                   parent=self.window):
            return
        try:
            self.store.delete(self.page)
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao excluir', str(error), parent=self.window)
            return
        self.notes.pop(self.page, None)
        self.fill_list()
        self.load(self.page)

    def close(self, _=None):
        if self.can_leave():
            self.window.destroy()

    def go_to_page(self):
        if self.can_leave():
            self.window.destroy()
            self.app.show_pdf_page(self.page)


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


class App:
    def __init__(self,root):
        self.r=root;root.title('Autos • PJe Offline');root.geometry('1250x800');root.configure(bg='#eeeae1'); self.doc=None;self.groups=[];self.g=None;self.pos=0;self.zoom=1.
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
        self.position_job = None
        self.pending_position = None
        self.reader = ttk.Frame(root)
        self.dragging = False
        self.auto_anchor = None
        self.auto_marker = None
        self.auto_job = None
        self.auto_target = None
        self.auto_row_offset = 0.0
        self.division_history = []
        self.index_alerts = 0
        bar=ttk.Frame(self.reader,padding=10);bar.pack(fill='x')
        ttk.Button(bar, text='Biblioteca', command=self.show_library).pack(side='left')
        ttk.Button(bar, text='Importar PDF', command=self.open).pack(side='left', padx=(8, 0))
        correction = ttk.Menubutton(bar, text='Corrigir divisões')
        correction_menu = tk.Menu(correction, tearoff=False, postcommand=self.update_correction_menu)
        correction_menu.add_command(label='Dividir na página atual…', command=self.split_group)
        correction_menu.add_command(label='Unir à peça anterior no PDF…', command=lambda: self.merge_group(-1))
        correction_menu.add_command(label='Unir à próxima peça no PDF…', command=lambda: self.merge_group(1))
        correction_menu.add_command(label='Alterar ID da peça…', command=self.edit_group_id)
        correction_menu.add_separator()
        correction_menu.add_command(label='Desfazer última correção', command=self.undo_division)
        self.correction_menu = correction_menu
        correction.configure(menu=correction_menu)
        correction.pack(side='left', padx=(8, 0))
        self.copy_text_button = ttk.Button(bar, text='Copiar texto', command=self.copy_text,
                                           state='disabled')
        self.copy_text_button.pack(side='left', padx=(8, 0))
        self.ocr_button = ttk.Button(bar, text='OCR da página', command=self.start_ocr,
                                     state='disabled')
        self.ocr_button.pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='Buscar no PDF', command=self.show_content_search).pack(
            side='left', padx=(8, 0),
        )
        ttk.Button(bar, text='Anotações', command=self.show_notes).pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='Favoritos', command=self.show_favorites).pack(side='left', padx=(8, 0))
        self.status=ttk.Label(bar,text='Abra um PDF integral do PJe');self.status.pack(side='left',padx=15)
        root.protocol('WM_DELETE_WINDOW', self.close)
        split=ttk.Panedwindow(self.reader,orient='horizontal');split.pack(fill='both',expand=True);left=ttk.Frame(split,padding=8);right=ttk.Frame(split,padding=8);split.add(left,weight=1);split.add(right,weight=3)
        self.q=tk.StringVar();e=ttk.Entry(left,textvariable=self.q);e.pack(fill='x');self.q.trace_add('write',lambda *_:self.populate());self.order=tk.StringVar(value=ORIGINAL);c=ttk.Combobox(left,textvariable=self.order,values=[ORIGINAL,REVERSED,OLDEST,NEWEST],state='readonly');c.pack(fill='x',pady=5);c.bind('<<ComboboxSelected>>',lambda _:self.populate())
        self.group_by_date = tk.BooleanVar(value=False)
        ttk.Checkbutton(left, text='Agrupar por data', variable=self.group_by_date,
                        command=self.populate).pack(anchor='w', pady=(0, 5))
        listing = ttk.Frame(left, width=425, height=300)
        listing.pack(fill='both', expand=True)
        listing.grid_propagate(False)
        listing.columnconfigure(0, weight=1)
        listing.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(listing, columns=('date', 'n', 'id', 'document'), show='headings',
                                 selectmode='browse')
        self.tree.heading('#0', text='Data')
        self.tree.column('#0', width=115, stretch=False)
        for column, label, width in [('date', 'Data', 95), ('n', 'Págs.', 45),
                                     ('id', 'ID', 115), ('document', 'Documento', 265)]:
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, stretch=False)
        self.tree.grid(row=0, column=0, sticky='nsew')
        list_y = ttk.Scrollbar(listing, orient='vertical', command=self.tree.yview)
        list_x = ttk.Scrollbar(listing, orient='horizontal', command=self.tree.xview)
        list_y.grid(row=0, column=1, sticky='ns')
        list_x.grid(row=1, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=list_y.set, xscrollcommand=list_x.set)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree_font = tkfont.nametofont('TkDefaultFont')
        nav=ttk.Frame(right);nav.pack(fill='x');self.title=ttk.Label(nav,text='',wraplength=650);self.title.pack(fill='x');controls=ttk.Frame(nav);controls.pack(fill='x',pady=6)
        for label,cmd in [('◀',lambda:self.move(-1)),('▶',lambda:self.move(1)),('−',lambda:self.scale(.8)),('+',lambda:self.scale(1.25)),('Copiar ID/pág.',self.copy),('Exportar peça',self.export)]:ttk.Button(controls,text=label,command=cmd).pack(side='left')
        ttk.Checkbutton(controls, text='Mão (H)', variable=self.hand_mode,
                        command=self.update_cursor).pack(side='left', padx=5)
        self.pageno=tk.StringVar();en=ttk.Entry(controls,textvariable=self.pageno,width=6);en.pack(side='left',padx=5);en.bind('<Return>',self.jump);self.count=ttk.Label(controls);self.count.pack(side='left')
        area = ttk.Frame(right)
        area.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(area, bg='#d8d5ce', highlightthickness=0,
                                takefocus=True, xscrollincrement=1, yscrollincrement=1)
        ys = ttk.Scrollbar(area, orient='vertical', command=self.canvas.yview)
        xs = ttk.Scrollbar(area, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=lambda first, last: self.on_scroll(ys, first, last),
                              xscrollcommand=xs.set)
        ys.pack(side='right', fill='y')
        xs.pack(side='bottom', fill='x')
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
        self.library_home = LibraryHome(root, self.open_library_entry, self.open)
        self.show_library()

    def show_library(self):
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
        self.r.update_idletasks()

    def save_reading_position(self):
        if self.position_job is not None:
            self.r.after_cancel(self.position_job)
            self.position_job = None
        if self.pending_position is not None:
            key, page = self.pending_position
            try:
                self.library.save_position(key, page)
            except sqlite3.Error:
                self.status.config(text='Não foi possível salvar a posição de leitura.')
            else:
                self.pending_position = None

    def toggle_hand(self, event):
        if event.widget.winfo_class() not in ('TEntry', 'Entry', 'Text', 'TCombobox'):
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
        if words:
            self.ocr_pages[number] = words
            self.status.config(text=f'OCR pronto na página {number + 1} do PDF. '
                                    'Desative a Mão e selecione o texto.')
        else:
            self.ocr_pages.pop(number, None)
            self.status.config(text=f'O OCR não encontrou texto na página {number + 1} do PDF.')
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

    def on_scroll(self, scrollbar, first, last):
        scrollbar.set(first, last)
        self.schedule_refresh()

    def resize(self, _):
        self.set_scroll_region()
        self.schedule_refresh()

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
        path = filedialog.askopenfilename(filetypes=[('PDF', '*.pdf')], parent=self.r)
        if not path:
            return
        if self.library is None:
            self.show_library()
            if self.library is None:
                return
        self.set_loading('Salvando cópia na biblioteca…')
        try:
            entry = self.library.import_pdf(path)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            self.finish_loading()
            messagebox.showerror('Erro ao importar PDF', str(error), parent=self.r)
            return
        self.open_library_entry(entry)

    def set_loading(self, text):
        self.library_home.feedback.config(text=text)
        self.status.config(text=text)
        self.r.update_idletasks()

    def finish_loading(self):
        if self.library and self.library_home.winfo_ismapped():
            self.library_home.refresh(self.library)
        if self.doc is not None:
            self.update_document_status()

    def open_library_entry(self, entry):
        if entry.key == self.library_key and self.doc is not None:
            self.update_document_status()
            self.show_reader()
            return
        if not self.confirm_discard_divisions():
            self.finish_loading()
            return
        self.set_loading('Indexando PDF…')
        doc = None
        try:
            doc = pymupdf.open(self.library.pdf(entry.key))
            groups, issues = index(doc)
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
        self.page_records = None
        self.ocr_pages.clear()
        if self.content_search:
            self.content_search.reset()
        self.groups = groups
        self.g = None
        self.index_alerts = len(issues)
        self.division_history.clear()
        self.update_document_status()
        self.show_reader()
        self.show_pdf_page(resume)

    def update_document_status(self):
        status = (f'{len(self.doc)} páginas • {len(self.groups)} blocos • '
                  f'{self.index_alerts} alertas na leitura automática')
        if self.division_history:
            status += f' • {len(self.division_history)} correções nesta sessão'
        self.status.config(text=status)

    def show_content_search(self, _=None):
        if self.doc is not None and self.reader.winfo_ismapped():
            self.stop_auto_scroll()
            if self.content_search is None:
                self.content_search = ContentSearch(self)
            self.content_search.show()
            return 'break'

    def show_pdf_page(self, number):
        position, group = self.find_pdf_page(number)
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

    def get_page_records(self):
        if self.page_records is None:
            data = Path(os.environ['LOCALAPPDATA']) / 'PJe Offline'
            self.page_records = PageRecords(data / 'anotacoes.sqlite3', self.library_key)
        return self.page_records

    def show_notes(self):
        if not self.g:
            return
        self.stop_auto_scroll()
        try:
            NotesDialog(self, self.get_page_records(), self.g['pages'][self.pos])
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao abrir anotações', str(error), parent=self.r)

    def show_favorites(self):
        if not self.g:
            return
        self.stop_auto_scroll()
        try:
            FavoritesDialog(self, self.get_page_records(), self.g['pages'][self.pos])
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror('Erro ao abrir favoritos', str(error), parent=self.r)

    def confirm_discard_divisions(self):
        return not self.division_history or messagebox.askyesno(
            'Descartar correções?',
            'As correções manuais ficam nesta sessão. Descartar as correções?',
            parent=self.r,
        )

    def close(self):
        if self.confirm_discard_divisions():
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
        self.apply_division(index, index + 1, [first, second], second, 0)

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
            updated = self.group_with_id(self.g['pages'], ident)
            self.apply_division(index, index + 1, [updated], updated, self.pos)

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
        merged = self.group_with_id(pages, ident)
        position = pages.index(self.g['pages'][self.pos])
        self.apply_division(start, end + 1, [merged], merged, position)

    def apply_division(self, start, stop, replacements, selected, position):
        self.division_history.append((self.groups, self.g, self.pos))
        self.groups = self.groups[:start] + replacements + self.groups[stop:]
        self.show_corrected_group(selected, position)

    def undo_division(self):
        if self.division_history:
            self.groups, selected, position = self.division_history.pop()
            self.show_corrected_group(selected, position)

    def show_corrected_group(self, selected, position):
        if self.content_search:
            self.content_search.reset()
        self.g = selected
        self.q.set('')
        self.build_layout(position)
        self.update_document_status()

    def populate(self):
        self.tree.delete(*self.tree.get_children())
        grouped = self.group_by_date.get()
        self.tree.configure(show='tree headings' if grouped else 'headings',
                            displaycolumns=('n', 'id', 'document') if grouped else '#all')
        query = self.q.get().casefold()
        title_width = 265
        id_width = 115
        for i, group in ordered_groups(self.groups, self.order.get()):
            searchable = ' '.join((group['id'], group['name'], group['date']))
            if query in searchable.casefold():
                date = group['date'][:10]
                parent = ''
                if grouped and group['id'] != 'Índice':
                    parent = f'date:{date}'
                    if not self.tree.exists(parent):
                        self.tree.insert('', 'end', iid=parent, text=date or 'Sem data', open=True)
                title_width = max(title_width, self.tree_font.measure(group['name']) + 16)
                id_width = max(id_width, self.tree_font.measure(group['id']) + 16)
                self.tree.insert(parent, 'end', iid=str(i),
                                 values=(date, len(group['pages']), group['id'], group['name']))
                if group is self.g:
                    self.tree.selection_set(str(i))
                    self.tree.see(str(i))
        self.tree.column('id', width=id_width)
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
        self.title.config(text=f"{group['name']} | ID {group['id']} | {group['date']}")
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
        self.count.config(text=f"/ {len(self.tops)} • PDF {pdf_page}/{len(self.doc)}")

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
        zoom = max(.3, min(3, self.zoom * factor))
        if zoom != self.zoom:
            self.zoom = zoom
            if self.g:
                self.build_layout(self.pos)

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
    root=tk.Tk();App(root);root.mainloop()
