"""Native Windows controls for the reading workspace."""
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

PAPER = '#fbf9f6'
STRIP = '#f2efeb'
INK = '#1c1b22'
MUTED = '#635e5c'
RULE = '#cec8c3'
BRICK = '#8d3324'
HOVER = '#e7dfd9'
CANVAS = '#494b4f'
FONT = ('Segoe UI', -15)
BOLD = ('Segoe UI', -15, 'bold')
HEADING = ('Segoe UI', -19, 'bold')

# Microsoft's Segoe MDL2 Assets icon set, bundled with Windows 10 and 11.
ICONS = {
    'pieces': '\ue8fd', 'search': '\ue721', 'favorites': '\ue734', 'hand': '\ue815',
    'notes': '\ue90a', 'library': '\ued25', 'file': '\ue8a5', 'copy': '\ue8c8',
    'shrink': '\ue96e', 'expand': '\ue970', 'minus': '\ue738', 'plus': '\ue710',
    'menu': '\ue712', 'save': '\ue74e', 'back': '\ue76b', 'next': '\ue76c',
}


def label(parent, text='', font=FONT, **options):
    return tk.Label(parent, text=text, bg=parent.cget('bg'), fg=INK, font=font,
                    anchor='w', borderwidth=0, **options)


def action(parent, text, command, *, primary=False, **options):
    bg = BRICK if primary else parent.cget('bg')
    button = tk.Button(parent, text=text, command=command, relief='flat', bd=0,
                       bg=bg, fg='white' if primary else INK, padx=options.pop('padx', 10), pady=6,
                       activebackground='#70281c' if primary else HOVER,
                       activeforeground='white' if primary else INK,
                       font=FONT, cursor='hand2', highlightthickness=0, **options)
    return button


def icon(parent, name, description, command, size=18):
    button = action(parent, ICONS[name], command)
    button.configure(font=('Segoe MDL2 Assets', -size), padx=6, pady=6)
    # Show the action name on hover and when navigating with the keyboard.
    def show(_):
        if getattr(button, 'tip', None):
            return
        tip = tk.Toplevel(button)
        button.tip = tip
        tip.overrideredirect(True)
        tip.attributes('-topmost', True)
        tk.Label(tip, text=description, bg=INK, fg='white', padx=7, pady=4,
                 font=('Segoe UI', -13)).pack()
        tip.geometry(f'+{button.winfo_rootx()}+{button.winfo_rooty()+button.winfo_height()+3}')

    def hide(_):
        if getattr(button, 'tip', None):
            button.tip.destroy()
            button.tip = None

    for event in ('<Enter>', '<FocusIn>'):
        button.bind(event, show)
    for event in ('<Leave>', '<FocusOut>', '<ButtonPress>', '<Unmap>'):
        button.bind(event, hide)
    return button


def divider(parent, side='left'):
    tk.Frame(parent, bg=RULE, width=1, height=19).pack(side=side, padx=9)


class NotesPanel(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=PAPER, width=350)
        self.pack_propagate(False)
        self.app = app
        self.store = None
        self.page = None
        self.notes = {}
        self.drafts = {}
        self.dates = {}
        self.rows = {}
        self.header = header = tk.Frame(self, bg=PAPER, height=49)
        header.pack(fill='x')
        header.pack_propagate(False)
        self.heading = label(header, 'Anotações', HEADING)
        self.heading.pack(side='left', padx=16)
        self.text_font = FONT
        icon(header, 'expand', 'Recolher anotações', app.toggle_notes).pack(side='right', padx=9)
        tk.Frame(self, bg=RULE, height=1).pack(fill='x')
        body = tk.Frame(self, bg=PAPER, padx=16, pady=15)
        body.pack(fill='both', expand=True)
        self.badge = label(body, font=('Segoe UI', -15))
        self.badge.config(bg='#ede6e0', padx=9, pady=4)
        self.badge.pack(anchor='w', pady=(0, 10))
        self.editor = tk.Text(body, height=7, width=1, wrap='word', font=FONT, undo=True,
                              bg='white', fg=INK, insertbackground=INK, relief='flat',
                              highlightthickness=1, highlightbackground='#afa7a2',
                              highlightcolor=BRICK, padx=10, pady=9, spacing1=1, spacing3=2)
        self.editor.pack(fill='x')
        self.editor.bind('<Control-s>', self.save)
        self.editor.bind('<Control-a>', self.select_all)
        self.editor.bind('<<Modified>>', self.modified)
        commands = tk.Frame(body, bg=PAPER)
        commands.pack(fill='x', pady=(12, 10))
        self.save_button = action(commands, 'Salvar anotação', self.save, primary=True)
        self.save_button.pack(side='right')
        self.delete_button = action(commands, 'Excluir', self.delete)
        self.delete_button.pack(side='left')
        self.feedback = label(body, font=('Segoe UI', -13))
        self.feedback.config(fg=MUTED)
        self.feedback.pack(fill='x', pady=(0, 5))
        tk.Frame(body, bg=RULE, height=1).pack(fill='x')
        self.listing = tk.Canvas(body, bg=PAPER, highlightthickness=0, width=1, height=1)
        self.listing.pack(fill='both', expand=True)
        self.inner = tk.Frame(self.listing, bg=PAPER)
        self.inner_id = self.listing.create_window(0, 0, window=self.inner, anchor='nw')
        self.listing.bind('<Configure>', self.resize_list)
        self.inner.bind('<Configure>', self.update_region)
        self.listing.bind('<MouseWheel>', self.scroll)
        self.inner.bind('<MouseWheel>', self.scroll)

    def set_wide(self, wide, height):
        font = ('Segoe UI', -18 if wide else -16)
        self.editor.configure(font=font, height=4 if height < 680 else 5 if wide else 6)
        self.header.configure(height=57 if wide else 49)
        self.badge.config(font=('Segoe UI', -16 if wide else -15))
        self.heading.configure(font=('Segoe UI', -21 if wide else -19, 'bold'))
        self.save_button.config(font=('Segoe UI', -16 if wide else -15, 'bold'), padx=16, pady=6)
        self.text_font = font
        for row in self.rows.values():
            row.preview.configure(font=font)

    def scroll(self, event):
        self.listing.yview_scroll(-int(event.delta / 120) * 3, 'units')
        return 'break'

    def update_region(self, _):
        self.listing.configure(scrollregion=self.listing.bbox('all'))

    def resize_list(self, event):
        self.listing.itemconfigure(self.inner_id, width=event.width)
        for row in self.rows.values():
            row.preview.config(wraplength=max(80, event.width - 5))

    def attach(self, store):
        notes = store.list() if store else {}
        dates = store.note_dates() if store else {}
        self.store, self.notes, self.dates = store, notes, dates
        self.page = None
        self.drafts.clear()
        self.rebuild()

    def select_all(self, _):
        self.editor.tag_add('sel', '1.0', 'end-1c')
        return 'break'

    def body(self):
        return self.editor.get('1.0', 'end-1c')

    def remember(self):
        if self.page is None:
            return
        body = self.body()
        if body != self.notes.get(self.page, ''):
            self.drafts[self.page] = body
        else:
            self.drafts.pop(self.page, None)

    def modified(self, _):
        if self.editor.edit_modified():
            self.editor.edit_modified(False)
            self.remember()
            self.update_feedback()

    def update_feedback(self):
        count = len(self.drafts)
        if self.page in self.drafts:
            text = 'Rascunho desta página'
        elif count:
            text = f'{count} página(s) com rascunho'
        else:
            text = ''
        self.feedback.config(text=text)

    def load(self, page):
        if page == self.page:
            return
        self.remember()
        previous = self.page
        self.page = page
        self.badge.config(text=f'Pág. {page + 1} do PDF')
        self.editor.delete('1.0', 'end')
        self.editor.insert('1.0', self.drafts.get(page, self.notes.get(page, '')))
        self.editor.edit_reset()
        self.editor.edit_modified(False)
        self.delete_button.configure(state='normal' if page in self.notes else 'disabled')
        self.update_feedback()
        if previous in self.drafts or previous in self.rows or page in self.rows:
            self.rebuild()

    def rebuild(self):
        for row in self.rows.values():
            row.destroy()
        self.rows.clear()
        for page in sorted(self.notes.keys() | self.drafts.keys(), reverse=True):
            if page == self.page:
                continue
            row = tk.Frame(self.inner, bg=PAPER, pady=15, cursor='hand2')
            row.pack(fill='x')
            self.rows[page] = row
            head = tk.Frame(row, bg=PAPER)
            head.pack(fill='x', pady=(0, 7))
            tag = label(head, f'Pág. {page + 1} do PDF', ('Segoe UI', -14))
            tag.config(bg='#ede6e0', padx=8, pady=3)
            tag.pack(side='left')
            date = label(head, 'Rascunho' if page in self.drafts else self.dates.get(page, ''),
                         ('Segoe UI', -13))
            date.config(fg=MUTED)
            date.pack(side='right')
            body = ' '.join(self.drafts.get(page, self.notes.get(page, '')).split())
            row.preview = label(row, body[:128] + ('…' if len(body) > 128 else ''),
                                font=self.text_font, justify='left', wraplength=max(80, self.listing.winfo_width() - 5))
            row.preview.pack(fill='x', pady=(0, 16))
            tk.Frame(row, bg=RULE, height=1).pack(fill='x')
            for widget in (row, head, tag, date, row.preview):
                widget.bind('<Button-1>', lambda _, number=page: self.app.show_pdf_page(number))
                widget.bind('<MouseWheel>', self.scroll)
        self.listing.yview_moveto(0)

    def save(self, _=None):
        self.remember()
        if not self.body().strip():
            self.feedback.config(text='Digite uma nota ou use Excluir.')
            return 'break'
        if self.persist({self.page: self.body()}):
            self.feedback.config(text='Anotação salva.')
        return 'break'

    def persist(self, changes):
        try:
            updated = self.store.save_many(changes)
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao salvar', str(error), parent=self.app.r)
            return False
        self.notes.update(changes)
        for page in changes:
            self.dates[page] = updated
            self.drafts.pop(page, None)
        self.delete_button.configure(state='normal' if self.page in self.notes else 'disabled')
        self.rebuild()
        self.update_feedback()
        return True

    def delete(self):
        if self.page not in self.notes or not messagebox.askyesno(
                'Excluir anotação', f'Excluir a anotação da página {self.page + 1}?', parent=self.app.r):
            return
        try:
            self.store.delete(self.page)
        except sqlite3.Error as error:
            messagebox.showerror('Erro ao excluir', str(error), parent=self.app.r)
            return
        page = self.page
        self.notes.pop(page)
        self.drafts.pop(page, None)
        self.dates.pop(page, None)
        self.page = None
        self.load(page)
        self.rebuild()

    def confirm(self):
        self.remember()
        if not self.drafts:
            return True
        answer = messagebox.askyesnocancel(
            'Anotações em edição', 'Salvar os rascunhos antes de sair da leitura?',
            parent=self.app.r,
        )
        if answer is None:
            return False
        if answer:
            for page, body in self.drafts.items():
                if not body.strip():
                    self.app.show_pdf_page(page)
                    self.app.show_notes()
                    self.feedback.config(text='Digite uma nota ou use Excluir.')
                    return False
            return self.persist(self.drafts.copy())
        self.drafts.clear()
        page = self.page
        self.page = None
        self.load(page)
        self.rebuild()
        return True

