"""Comparação local entre duas exportações integrais do mesmo processo."""
import re
from collections import Counter
from dataclasses import dataclass
from tkinter import simpledialog, ttk

import pymupdf


PROCESS_NUMBER = re.compile(r'(?<!\d)\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}(?!\d)')
COVER_NUMBER = re.compile(
    r'(?im)^\s*(?:n[uú]mero(?:\s+do\s+processo)?|processo(?:\s+n[º°o.]*)?)'
    r'\s*[:\-]?\s*(' + PROCESS_NUMBER.pattern + r')'
)


def case_identity(title, document=None):
    # A reference to another lawsuit in the body is not a process identifier.
    if document is not None:
        cover = set(COVER_NUMBER.findall(document[0].get_text()[:1800]))
        if cover:
            return next(iter(cover)) if len(cover) == 1 else ''
    numbers = set(PROCESS_NUMBER.findall(title))
    return next(iter(numbers)) if len(numbers) == 1 else ''


def piece_ids(groups):
    return {g['id'] for g in groups if g['id'].isascii() and g['id'].isdigit()}


def unique_pieces(groups):
    counts = Counter(g['id'] for g in groups)
    return {g['id']: g for g in groups if counts[g['id']] == 1 and g['id'].isascii()
            and g['id'].isdigit()}


def page_signature(page):
    # A PDF export may flatten or omit interactive stamps. Read the page
    # content without their appearance streams, including on rotated pages.
    bounds = page.rect
    limit = bounds.y1 - min(70, bounds.height * .09)
    display = page.get_displaylist(annots=False)
    blocks = pymupdf.TextPage(display.get_textpage()).extractBLOCKS()
    text = ' '.join(' '.join(block[4].split()) for block in blocks
                    if block[6] == 0 and block[1] < limit and block[4].strip())
    area = page.rect.get_area()
    images = tuple(sorted(item['digest'] for item in page.get_image_info(hashes=True)
                          if pymupdf.Rect(item['bbox']).get_area() > area * .05))
    if not images and not text:
        return None
    return text, images


def unique_bodies(document, group):
    # Some exports carry the ID in a header and omit local pagination.
    # Use the body only if it occurs exactly once within that same piece.
    lookup = {}
    for number in group['pages']:
        signature = page_signature(document[number])
        if signature is not None:
            lookup[signature] = number if signature not in lookup else None
    return lookup


def map_pages(old, old_groups, new, new_groups, wanted):
    previous = unique_pieces(old_groups)
    current = unique_pieces(new_groups)
    mapped = {}
    for ident in previous.keys() & current.keys():
        before, after = previous[ident], current[ident]
        if not wanted.intersection(before['pages']):
            continue
        if before['date'] and after['date'] and before['date'] != after['date']:
            continue
        if all(n is None for g in (before, after) for n in g['numbers']):
            sources = unique_bodies(old, before)
            targets = unique_bodies(new, after)
            for signature, source in sources.items():
                if source in wanted and targets.get(signature) is not None:
                    mapped[source] = targets[signature]
            continue
        # A repeated local page or a changed sequence needs review.
        if any(g['numbers'] != list(range(1, len(g['pages']) + 1)) for g in (before, after)):
            continue
        for source, target in zip(before['pages'], after['pages']):
            if source not in wanted:
                continue
            old_body = page_signature(old[source])
            if old_body is not None and old_body == page_signature(new[target]):
                mapped[source] = target
    return mapped


@dataclass
class Comparison:
    store: object
    mapping: dict
    added: tuple
    missing: tuple
    pending: tuple
    position: int
    notes: int
    favorites: int
    common: int


def compare_editions(old, old_groups, new, new_groups, store, position):
    earlier, latest = piece_ids(old_groups), piece_ids(new_groups)
    new_ids = latest - earlier
    added = tuple(dict.fromkeys(g['id'] for g in new_groups if g['id'] in new_ids))
    notes = set(store.list())
    favorites = set(store.favorites())
    marked = notes | favorites
    recognized = {page for _, page, _, _ in store.ocr_list(store.document_key)}
    mapping = map_pages(old, old_groups, new, new_groups, marked | recognized | {position})
    resume = mapping.get(position, 0)
    return Comparison(
        store, mapping, added, tuple(sorted(earlier - latest)),
        tuple(sorted(marked - mapping.keys())), resume,
        len(notes & mapping.keys()), len(favorites & mapping.keys()), len(earlier & latest),
    )


class UpdateDialog(simpledialog.Dialog):
    """True links the versions. False keeps a separate entry. None cancels."""
    def __init__(self, parent, previous, title, groups, comparison):
        self.previous = previous
        self.filename = title
        self.groups = groups
        self.comparison = comparison
        super().__init__(parent, title='Atualizar autos')

    def body(self, parent):
        report = self.comparison
        ttk.Label(parent, text=self.previous.case_number or 'Confira se os PDFs são do mesmo processo',
                  font=('Segoe UI', -18, 'bold')).pack(anchor='w', pady=(6, 8))
        ttk.Label(parent, text=f'Base • versão {self.previous.revision} • {self.previous.title}',
                  wraplength=660).pack(anchor='w')
        ttk.Label(parent, text=f'Importação • {self.filename}', wraplength=660).pack(anchor='w')
        ttk.Separator(parent).pack(fill='x', pady=10)
        count = len(report.added)
        new_label = '1 ID novo' if count == 1 else f'{count} IDs novos'
        ttk.Label(parent, text=f'{new_label}  •  {report.common} em comum  •  '
                              f'{len(report.missing)} ausentes nesta exportação',
                  font=('Segoe UI', -15, 'bold')).pack(anchor='w')
        if report.added:
            frame = ttk.Frame(parent)
            frame.pack(fill='both', expand=True, pady=(8, 0))
            listing = ttk.Treeview(frame, columns=('id', 'name', 'date', 'page'),
                                   show='headings', height=min(7, len(report.added) + 1))
            for column, heading, width in [('id', 'ID novo', 115), ('name', 'Peça', 290),
                                           ('date', 'Data', 135), ('page', 'Pág. PDF', 84)]:
                listing.heading(column, text=heading)
                listing.column(column, width=width, stretch=column == 'name')
            scroll = ttk.Scrollbar(frame, orient='vertical', command=listing.yview)
            listing.configure(yscrollcommand=scroll.set)
            scroll.pack(side='right', fill='y')
            listing.pack(fill='both', expand=True)
            added = set(report.added)
            for group in self.groups:
                if group['id'] in added:
                    listing.insert('', 'end', values=(group['id'], group['name'], group['date'],
                                                       group['pages'][0] + 1))
        notes = '1 anotação' if report.notes == 1 else f'{report.notes} anotações'
        favorites = '1 favorito' if report.favorites == 1 else f'{report.favorites} favoritos'
        ttk.Label(parent, text=f'Cópia para a nova versão: {notes} e {favorites}. '
                              'A versão anterior fica na biblioteca.',
                  wraplength=650).pack(anchor='w', pady=(12, 4))
        if report.pending:
            pages = ', '.join(str(p + 1) for p in report.pending[:12])
            if len(report.pending) > 12:
                pages += '…'
            ttk.Label(parent, text=f'Marcações mantidas só na versão anterior por falta de '
                      f'correspondência segura. Páginas do PDF anterior: {pages}.',
                      foreground='#8d3324', wraplength=650).pack(anchor='w')
        if not self.previous.case_number:
            ttk.Label(parent, text='Confira os IDs em comum antes de vincular os arquivos.',
                      foreground='#8d3324').pack(anchor='w', pady=(5, 0))
        if report.missing:
            ttk.Label(parent, text='A nova exportação pode ser parcial ou mais antiga.',
                      foreground='#8d3324').pack(anchor='w', pady=(5, 0))

    def buttonbox(self):
        bar = ttk.Frame(self, padding=10)
        bar.pack(fill='x')
        ttk.Button(bar, text='Cancelar', command=self.cancel).pack(side='left')
        ttk.Button(bar, text='Importar separado', command=self.separate).pack(side='right', padx=6)
        ttk.Button(bar, text='Atualizar autos', command=self.ok).pack(side='right')
        self.bind('<Escape>', self.cancel)

    def apply(self):
        self.result = True

    def separate(self):
        self.result = False
        self.cancel()
