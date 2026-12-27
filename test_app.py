"""Execute com: py -3 -m unittest"""
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

import app
from updates import compare_editions

WORDS = [(pymupdf.Rect(1, 2, 30, 40), 'sentença', 0), (pymupdf.Rect(31, 2, 60, 40), 'fictícia', 0)]


def make_pdf(path, pieces):
    with pymupdf.open() as doc:
        for ident, count in pieces:
            for number in range(1, count + 1):
                page = doc.new_page()
                page.insert_text((72, 100), f'Conteudo {ident} folha {number}')
                page.insert_text((72, 820), f'Num. {ident} - Pág. {number}')
        doc.save(path)


class SavedWorkTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        environment = patch.dict(os.environ, LOCALAPPDATA=str(self.folder))
        environment.start()
        self.addCleanup(environment.stop)
        for name in ('showerror', 'askyesno'):
            box = patch.object(app.messagebox, name, return_value=True)
            setattr(self, name, box.start())
            self.addCleanup(box.stop)
        self.pdf = self.folder / 'autos.pdf'
        make_pdf(self.pdf, [('11111', 4), ('22222', 3), ('33333', 2)])
        self.start()
        self.entry = self.app.library.import_pdf(self.pdf)
        self.app.open_library_entry(self.entry)
        self.root.update()

    def tearDown(self):
        self.app.close()
        self.showerror.assert_not_called()

    def start(self):
        self.root = tk.Tk()
        self.app = app.App(self.root)

    def reopen(self):
        self.app.close()
        self.start()
        self.app.open_library_entry(self.entry)
        self.root.update()

    def ids(self):
        return [(group['id'], len(group['pages'])) for group in self.app.groups]

    def correct(self, page, ident, action):
        self.app.show_pdf_page(page)
        with patch.object(app.simpledialog, 'askstring', return_value=ident):
            action()

    def open_dialog(self):
        created = []
        original = app.HistoryDialog.__init__

        def record(dialog, *args):
            created.append(dialog)
            original(dialog, *args)

        with patch.object(app.HistoryDialog, '__init__', record):
            self.app.show_history()
        self.root.update()
        return created[0]

    def test_ocr_and_corrections_survive_restart_and_undo(self):
        self.assertEqual(self.ids(), [('11111', 4), ('22222', 3), ('33333', 2)])
        self.app.get_page_records().save_ocr(5, WORDS)
        self.correct(2, '44444', self.app.split_group)
        self.assertEqual(self.app.g['id'], '44444')
        self.correct(7, '22222', lambda: self.app.merge_group(-1))
        corrected = [('11111', 2), ('44444', 2), ('22222', 5)]
        self.assertEqual(self.ids(), corrected)
        self.reopen()
        self.assertEqual(self.ids(), corrected)
        self.assertEqual(self.app.ocr_pages, {5: WORDS})
        self.app.undo_division()
        self.app.undo_division()
        self.reopen()
        self.assertEqual(self.ids(), [('11111', 4), ('22222', 3), ('33333', 2)])

    def test_removing_a_correction_removes_only_its_dependents(self):
        self.correct(2, '44444', self.app.split_group)
        self.correct(2, '55555', self.app.edit_group_id)
        self.correct(8, '66666', self.app.split_group)
        dialog = self.open_dialog()
        first = next(row for row, item in dialog.rows.items() if item[3] == 1)
        self.assertEqual(dialog.rows[first][2], 2)
        dialog.listing.selection_set(first)
        dialog.remove()
        self.assertIn('posteriores', self.askyesno.call_args.args[1])
        self.assertEqual(self.ids(), [('11111', 4), ('22222', 3), ('33333', 1), ('66666', 1)])

    def test_clearing_ocr_keeps_corrections_notes_and_favorites(self):
        store = self.app.get_page_records()
        store.save_ocr(1, WORDS)
        store.save(1, 'nota')
        store.set_favorite(1, True)
        self.correct(2, '44444', self.app.split_group)
        other = app.PageRecords(store.path, 'outro')
        other.save_ocr(0, WORDS)
        dialog = self.open_dialog()
        self.assertEqual(len(dialog.rows), 2)
        self.askyesno.return_value = False
        dialog.clear()
        self.assertEqual(len(dialog.rows), 2)
        self.askyesno.return_value = True
        dialog.clear('ocr')
        self.assertEqual((store.ocr(), self.app.ocr_pages, len(other.ocr())), ({}, {}, 1))
        self.assertEqual(self.ids()[:2], [('11111', 2), ('44444', 2)])
        dialog.everything.set(True)
        dialog.refresh()
        dialog.clear()
        self.assertEqual((other.ocr(), store.corrections()), ({}, []))
        self.assertEqual((store.list(), store.favorites()), ({1: 'nota'}, [1]))
        self.assertNotIn('sentença'.encode(), store.path.read_bytes())

    def test_history_opens_from_the_library(self):
        self.correct(2, '44444', self.app.split_group)
        self.app.show_library()
        self.root.update()
        dialog = self.open_dialog()
        self.assertTrue(dialog.everything.get())
        dialog.clear()
        self.assertEqual(self.ids()[0], ('11111', 4))

    def test_correction_that_no_longer_fits_is_skipped(self):
        store = self.app.get_page_records()
        store.add_correction('Troca de ID', [dict(id='9', name='', date='', pages=[1, 2], numbers=[1, 2])])
        self.reopen()
        self.assertEqual(self.ids()[0], ('11111', 4))
        self.assertIn('sem correspondência', self.app.document_status())

    def test_update_carries_ocr_of_identical_pages(self):
        store = self.app.get_page_records()
        store.save_ocr(5, WORDS)
        newer = self.folder / 'nova.pdf'
        make_pdf(newer, [('99999', 1), ('11111', 4), ('22222', 3), ('33333', 2)])

        def review(base, pdf):
            groups, _ = app.index(pdf)
            return compare_editions(self.app.doc, self.app.base_groups, pdf, groups, store, 0)

        entry = self.app.library.import_pdf(newer, previous=self.entry, review=review)
        self.app.open_library_entry(entry)
        self.assertEqual(self.app.ocr_pages, {6: WORDS})
        self.assertEqual(entry.pending, ())


if __name__ == '__main__':
    unittest.main()
