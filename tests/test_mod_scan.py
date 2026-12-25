# -*- coding: utf-8 -*-

import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from unittest.mock import patch

import shiboken6
from PySide6.QtCore import QEvent, QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from packer.dbpf import DbpfPackage
from packer.resource import ResourceID
from packer.stbl import Stbl
from singletons.config import config
from singletons.signals import window_signals
from singletons.state import app_state
from singletons.undo import undo
from storages.container import Container
from storages.dictionaries import DictionariesStorage
from storages.mod_scan import (
    STATUS_COMPLETE,
    STATUS_NO_TEXT,
    STATUS_PARTIAL,
    STATUS_UNREADABLE,
    STATUS_UNTRANSLATED,
    ModScanRequest,
    find_packages,
    has_letters,
    scan_mod_folder_task,
)
from storages.packages import PackagesStorage
from utils.constants import FLAG_PROGRESS, FLAG_UNVALIDATED, FLAG_VALIDATED
from utils.task_runner import CancellationToken, CancelledTask
from windows import main_window
from windows.main_window import MainWindow
from windows.mod_scan_dialog import ModScanDialog

ENGLISH = {1: 'Hello there', 2: 'Good night'}


def app():
    return QApplication.instance() or QApplication([])


class Reporter:

    def __init__(self, on_progress=lambda: None):
        self.on_progress = on_progress
        self.names = []

    def progress(self, current=0, total=0, message=''):
        self.names.append(message)
        self.on_progress()


def write_package(path, tables, instance=1):
    """tables: {locale: {string id: text}}"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with DbpfPackage.write(path) as dbfile:
        for locale, strings in tables.items():
            rid = ResourceID(group=0, instance=instance, type=0x220557DA).convert_instance(locale)
            stbl = Stbl(rid)
            for key, value in strings.items():
                stbl.add(key, value)
            dbfile.put(rid, stbl.binary)


class ModFolderTestCase(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def write(self, name, tables, instance=1):
        path = os.path.join(self.folder, name)
        write_package(path, tables, instance)
        return path

    def scan(self, destination='VI_VN'):
        rows = scan_mod_folder_task(
            CancellationToken(), Reporter(), ModScanRequest(self.folder, 'ENG_US', destination))
        return {row.name.replace(os.sep, '/'): row for row in rows}

    def assertRow(self, row, status, strings, translated):
        self.assertEqual((row.status, row.strings, row.translated), (status, strings, translated), row.name)


class ModScanTaskTests(ModFolderTestCase):

    def test_status_of_each_package(self):
        self.write('untranslated.package', {'ENG_US': ENGLISH}, instance=1)
        self.write('partial.package', {'ENG_US': ENGLISH, 'VI_VN': {1: 'Xin chào', 2: 'Good night'}}, instance=2)
        self.write('complete.package', {'ENG_US': ENGLISH, 'VI_VN': {1: 'Xin chào', 2: 'Ngủ ngon'}}, instance=3)
        self.write('deep/sub/french.package', {'FRE_FR': ENGLISH}, instance=4)
        self.write('empty.package', {}, instance=5)

        rows = self.scan()

        self.assertRow(rows['untranslated.package'], STATUS_UNTRANSLATED, 2, 0)
        self.assertRow(rows['partial.package'], STATUS_PARTIAL, 2, 1)
        self.assertRow(rows['complete.package'], STATUS_COMPLETE, 2, 2)
        self.assertRow(rows['deep/sub/french.package'], STATUS_UNTRANSLATED, 2, 0)
        self.assertRow(rows['empty.package'], STATUS_NO_TEXT, 0, 0)

    def test_text_without_letters_does_not_keep_a_package_partial(self):
        strings = {1: 'Hello', 2: '{0.SimFirstName}', 3: 'DJ'}
        self.write('mod.package', {'ENG_US': strings, 'VI_VN': {**strings, 1: 'Xin chào'}})

        self.assertRow(self.scan()['mod.package'], STATUS_COMPLETE, 3, 3)
        self.assertFalse(has_letters('<b>{0.Number}</b>\\n 100%'))

    def test_translation_in_a_separate_package_is_counted(self):
        self.write('creator/mod.package', {'ENG_US': ENGLISH})
        self.write('translations/anything.package', {'VI_VN': {1: 'Xin chào', 2: 'Ngủ ngon'}})

        rows = self.scan()

        self.assertRow(rows['creator/mod.package'], STATUS_COMPLETE, 2, 2)
        self.assertEqual(
            rows['creator/mod.package'].translations, (os.path.join('translations', 'anything.package'),))
        self.assertTrue(rows['translations/anything.package'].translation_file)
        self.assertEqual(rows['translations/anything.package'].status, STATUS_NO_TEXT)

    def test_translation_saved_to_the_english_slot_is_counted(self):
        self.write('mod.package', {'ENG_US': ENGLISH})
        self.write('1_mod_VI_VN.package', {'ENG_US': {1: 'Xin chào', 2: 'Good night'}})

        rows = self.scan()

        self.assertRow(rows['mod.package'], STATUS_PARTIAL, 2, 1)
        self.assertTrue(rows['1_mod_VI_VN.package'].translation_file)

    def test_unrelated_translation_does_not_count(self):
        self.write('mod.package', {'ENG_US': ENGLISH}, instance=1)
        self.write('other.package', {'VI_VN': {1: 'Xin chào', 2: 'Ngủ ngon'}}, instance=2)

        rows = self.scan()

        self.assertRow(rows['mod.package'], STATUS_UNTRANSLATED, 2, 0)
        self.assertRow(rows['other.package'], STATUS_COMPLETE, 2, 2)

    def test_damaged_packages_do_not_stop_the_scan(self):
        self.write('good.package', {'ENG_US': ENGLISH})
        cut = self.write('cut.package', {'ENG_US': ENGLISH})
        with open(cut, 'r+b') as fp:
            fp.truncate(os.path.getsize(cut) - 20)
        for name, content in (('empty.package', b''), ('text.package', b'not a package')):
            with open(os.path.join(self.folder, name), 'wb') as fp:
                fp.write(content)

        rows = self.scan()

        self.assertRow(rows['good.package'], STATUS_UNTRANSLATED, 2, 0)
        for name in ('cut.package', 'empty.package', 'text.package'):
            self.assertEqual(rows[name].status, STATUS_UNREADABLE, name)
            self.assertTrue(rows[name].error, name)

    def test_translation_pack_in_another_language_is_not_an_untranslated_mod(self):
        self.write('mod.package', {'ENG_US': ENGLISH})
        self.write('mod_fr.package', {'FRE_FR': {1: 'Salut', 2: 'Bonne nuit'}})

        rows = self.scan()

        self.assertRow(rows['mod.package'], STATUS_UNTRANSLATED, 2, 0)
        self.assertTrue(rows['mod_fr.package'].translation_file)
        self.assertEqual(rows['mod_fr.package'].status, STATUS_NO_TEXT)

    def test_mod_without_english_is_paired_with_its_english_slot_translation(self):
        self.write('mod.package', {'KOR_KR': ENGLISH})
        self.write('1_mod_VI_VN.package', {'ENG_US': {1: 'Xin chào', 2: 'Ngủ ngon'}})

        rows = self.scan()

        self.assertRow(rows['mod.package'], STATUS_COMPLETE, 2, 2)
        self.assertTrue(rows['1_mod_VI_VN.package'].translation_file)

    def test_empty_table_does_not_hide_the_others(self):
        path = os.path.join(self.folder, 'mod.package')
        with DbpfPackage.write(path) as dbfile:
            for instance, content in ((1, None), (2, b'')):
                rid = ResourceID(group=0, instance=instance, type=0x220557DA).convert_instance('ENG_US')
                stbl = Stbl(rid)
                stbl.add(1, 'Hello')
                dbfile.put(rid, stbl.binary if content is None else content)

        self.assertRow(self.scan()['mod.package'], STATUS_UNTRANSLATED, 1, 0)

    def test_many_empty_tables_still_count_towards_the_limit(self):
        path = os.path.join(self.folder, 'shared.package')
        rid = ResourceID(group=0, instance=0, type=0x220557DA).convert_instance('ENG_US')
        with DbpfPackage.write(path) as dbfile:
            dbfile.put(rid, b'')
            entry = dbfile[rid]
            self.assertGreater(entry.locator.length, 0)
            for index in range(1, 1000):
                other = rid._replace(instance=rid.instance + index)
                dbfile._index_cache[other] = entry._replace(id=other)

        with patch('storages.mod_scan.MAX_TABLE_BYTES', 5000):
            row = self.scan()['shared.package']

        self.assertEqual(row.status, STATUS_UNREADABLE)
        self.assertIn('Too much text', row.error)

    def test_oversized_table_is_refused_before_it_is_unpacked(self):
        self.write('mod.package', {'ENG_US': {1: 'word ' * 2000}})

        with patch('storages.mod_scan.MAX_TABLE_BYTES', 5000):
            row = self.scan()['mod.package']

        self.assertEqual(row.status, STATUS_UNREADABLE)
        self.assertIn('Damaged resource', row.error)

    def test_unmarked_english_slot_vietnamese_counts_as_translated(self):
        self.write('saved.package', {'ENG_US': {1: 'Xin chào bạn', 2: unicodedata.normalize('NFD', 'Ngủ ngon')}})

        self.assertRow(self.scan()['saved.package'], STATUS_COMPLETE, 2, 2)
        self.assertRow(self.scan(destination='FRE_FR')['saved.package'], STATUS_UNTRANSLATED, 2, 0)

    def test_untranslated_names_and_numbers_in_a_vietnamese_package(self):
        self.write('saved.package', {'ENG_US': {1: 'Xin chào bạn', 2: 'Bella Goth', 3: 'Ngủ ngon', 4: '123'}})

        self.assertRow(self.scan()['saved.package'], STATUS_PARTIAL, 4, 3)

    def test_unmarked_english_slot_translation_is_paired_with_its_mod(self):
        self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: '123'}})
        self.write('mod viet hoa.package', {'ENG_US': {1: 'Xin chào bạn', 2: 'Ngủ ngon', 3: '123'}})

        rows = self.scan()

        self.assertRow(rows['mod.package'], STATUS_COMPLETE, 3, 3)
        self.assertEqual(rows['mod.package'].translations, ('mod viet hoa.package',))
        self.assertTrue(rows['mod viet hoa.package'].translation_file)

    def test_shared_accents_count_only_in_a_mostly_vietnamese_file(self):
        self.write('saved.package', {'ENG_US': {
            1: 'Ngủ ngon', 2: 'Xin chào bạn', 3: 'Đi ngủ', 4: 'Bánh Mì', 5: unicodedata.normalize('NFD', 'Cà Phê'),
            6: 'Bella Goth', 7: 'Mũ', 8: 'Tạm biệt', 9: 'Câștig mare', 10: 'Chúc mừng', 11: 'Lưu trò chơi'}}, 1)
        self.write('english.package', {'ENG_US': {1: 'Good night', 2: 'Déjà vu', 3: 'Đặng Thị Hương'}}, 2)

        rows = self.scan()

        self.assertRow(rows['saved.package'], STATUS_PARTIAL, 11, 9)
        self.assertRow(rows['english.package'], STATUS_PARTIAL, 3, 1)

    def test_a_file_name_marker_alone_does_not_make_shared_accents_vietnamese(self):
        self.write('mod_vi_vn.package', {'ENG_US': {1: 'Good night', 2: 'Café Bella', 3: 'Déjà vu'}})

        self.assertRow(self.scan()['mod_vi_vn.package'], STATUS_UNTRANSLATED, 3, 0)

    def test_shared_accents_of_a_vietnamese_file_are_paired_with_its_mod(self):
        self.write('mod.package', {'ENG_US': {1: 'Good night', 2: 'Hello there', 3: 'Bread'}})
        self.write('mod viet hoa.package', {'ENG_US': {1: 'Ngủ ngon', 2: 'Xin chào bạn', 3: 'Bánh Mì'}})

        self.assertRow(self.scan()['mod.package'], STATUS_COMPLETE, 3, 3)

    def test_one_vietnamese_name_does_not_make_an_english_mod_a_translation(self):
        self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'Đặng Thị Hương'}})
        self.write('copy.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'Đặng Thị Hương'}})

        rows = self.scan()

        for name in ('mod.package', 'copy.package'):
            self.assertFalse(rows[name].translation_file)
            self.assertRow(rows[name], STATUS_PARTIAL, 3, 1)

    def test_accented_letters_of_other_languages_are_not_vietnamese(self):
        self.write('mod.package', {'ENG_US': {
            1: 'Déjà vu à côté', 2: 'Für Öl', 3: 'Żółć i gęś', 4: 'São João', 5: 'Řeč čápů', 6: 'Être ou ne pas être'}})

        self.assertRow(self.scan()['mod.package'], STATUS_UNTRANSLATED, 6, 0)

    def test_romanian_and_croatian_are_not_vietnamese(self):
        self.write('romanian.package', {'ENG_US': {1: 'Casă nouă', 2: 'Bucătărie mare', 3: 'Șemineu și masă'}}, 1)
        self.write('croatian.package', {'ENG_US': {1: 'Također', 2: 'Čovjek i pas', 3: 'Đurđica'}}, 2)

        rows = self.scan()

        self.assertRow(rows['romanian.package'], STATUS_UNTRANSLATED, 3, 0)
        self.assertRow(rows['croatian.package'], STATUS_UNTRANSLATED, 3, 0)

    def test_a_foreign_name_does_not_disqualify_a_vietnamese_package(self):
        self.write('saved.package', {'ENG_US': {1: 'Cảm ơn Igor Klobučar', 2: 'Ngủ ngon', 3: 'Đang ăn'}})

        self.assertRow(self.scan()['saved.package'], STATUS_COMPLETE, 3, 3)

    def test_tables_that_cannot_be_decoded_are_unreadable(self):
        path = self.write('compression.package', {'ENG_US': ENGLISH})
        with open(path, 'r+b') as fp:
            fp.seek(64)
            index_pos = struct.unpack('<I', fp.read(4))[0]
            fp.seek(index_pos + 32)
            fp.write(struct.pack('<H', 0x1234))
        rid = ResourceID(group=0, instance=1, type=0x220557DA).convert_instance('ENG_US')
        with DbpfPackage.write(os.path.join(self.folder, 'signature.package')) as dbfile:
            dbfile.put(rid, b'not a string table')

        rows = self.scan()

        for name in ('compression.package', 'signature.package'):
            self.assertEqual(rows[name].status, STATUS_UNREADABLE, name)

    def write_shared_table(self, strings, entries):
        """A small file whose index points many times at the same compressed table."""
        path = os.path.join(self.folder, 'shared.package')
        rid = ResourceID(group=0, instance=0, type=0x220557DA).convert_instance('ENG_US')
        stbl = Stbl(rid)
        for key, value in strings.items():
            stbl.add(key, value)
        with DbpfPackage.write(path) as dbfile:
            dbfile.put(rid, stbl.binary)
            entry = dbfile[rid]
            for index in range(1, entries):
                other = rid._replace(instance=rid.instance + index)
                dbfile._index_cache[other] = entry._replace(id=other)
        return path

    def test_more_strings_than_any_real_package_are_refused(self):
        self.write_shared_table({key: 'word' for key in range(1000)}, entries=501)

        row = self.scan()['shared.package']

        self.assertEqual(row.status, STATUS_UNREADABLE)
        self.assertIn('Too much text', row.error)

    def test_more_string_table_bytes_than_any_real_package_are_refused(self):
        self.write_shared_table({1: 'x' * 65000}, entries=1100)

        row = self.scan()['shared.package']

        self.assertEqual(row.status, STATUS_UNREADABLE)
        self.assertIn('Too much text', row.error)

    def test_unreadable_subfolder_is_listed(self):
        app()
        self.write('open/mod.package', {'ENG_US': ENGLISH})
        self.write('locked/mod.package', {'ENG_US': ENGLISH})
        scandir = os.scandir

        def locked(path='.'):
            if os.path.basename(path) == 'locked':
                raise PermissionError(13, 'Access is denied', path)
            return scandir(path)

        with patch('os.scandir', locked):
            rows = self.scan()

        self.assertEqual(sorted(rows), ['locked/', 'open/mod.package'])
        self.assertEqual(rows['locked/'].status, STATUS_UNREADABLE)
        self.assertIn('Access is denied', rows['locked/'].error)

        dialog = ModScanDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.set_folder(self.folder)
        with patch('os.scandir', locked):
            dialog.scan()
            deadline = time.monotonic() + 20
            while dialog.handle is not None and time.monotonic() < deadline:
                QTest.qWait(10)
        dialog.table.selectAll()
        dialog.open_selected()
        self.assertEqual(dialog.selected_paths, [os.path.join(self.folder, 'open', 'mod.package')])

    def test_cancel_stops_between_packages(self):
        for index in range(5):
            self.write(f'mod{index}.package', {'ENG_US': ENGLISH})
        token = CancellationToken()
        reporter = Reporter(on_progress=token.cancel)

        with self.assertRaises(CancelledTask):
            scan_mod_folder_task(token, reporter, ModScanRequest(self.folder, 'ENG_US', 'VI_VN'))

        self.assertEqual(reporter.names, ['mod0.package'])

    def test_scan_changes_nothing_in_the_folder(self):
        self.write('mod.package', {'ENG_US': ENGLISH})

        def snapshot():
            stat = os.stat(os.path.join(self.folder, 'mod.package'))
            return os.listdir(self.folder), stat.st_size, stat.st_mtime_ns

        before = snapshot()
        self.scan()

        self.assertEqual(snapshot(), before)

    def test_folder_links_that_loop_are_followed_once(self):
        self.write('sub/mod.package', {'ENG_US': ENGLISH})
        for link, target in (
                (os.path.join(self.folder, 'sub', 'back'), self.folder),
                (os.path.join(self.folder, 'sub', 'up'), os.path.dirname(self.folder)),
        ):
            if sys.platform == 'win32':
                import _winapi
                _winapi.CreateJunction(target, link)
            else:
                os.symlink(target, link, target_is_directory=True)
            self.addCleanup(os.rmdir if sys.platform == 'win32' else os.remove, link)

        found = find_packages(self.folder, CancellationToken())

        self.assertEqual(found, [os.path.join(self.folder, 'sub', 'mod.package')])

    def test_missing_folder_is_an_error(self):
        with self.assertRaises(OSError):
            find_packages(os.path.join(self.folder, 'missing'), CancellationToken())


class ModScanDialogTests(ModFolderTestCase):

    def setUp(self):
        super().setUp()
        app()
        for section, option, value in (
                ('interface', 'language', 'en_US'),
                ('translation', 'source', 'ENG_US'),
                ('translation', 'destination', 'VI_VN'),
        ):
            self.addCleanup(config.set_value, section, option, config.value(section, option))
            config.set_value(section, option, value)
        self.dialog = ModScanDialog()
        self.addCleanup(self.dialog.deleteLater)

    def wait_for_scan(self):
        deadline = time.monotonic() + 20
        while self.dialog.handle is not None:
            self.assertLess(time.monotonic(), deadline, 'scan did not finish')
            QTest.qWait(10)

    def run_scan(self):
        self.dialog.set_folder(self.folder)
        self.dialog.scan()
        self.wait_for_scan()

    def shown(self):
        proxy = self.dialog.proxy
        return [proxy.index(row, 0).data() for row in range(proxy.rowCount())]

    def fill_folder(self):
        self.write('b_untranslated.package', {'ENG_US': ENGLISH}, instance=1)
        self.write('a_complete.package', {'ENG_US': {1: 'Hello'}, 'VI_VN': {1: 'Xin chào'}}, instance=2)

    def test_search_status_filter_and_sorting(self):
        self.fill_folder()
        self.run_scan()

        self.assertEqual(self.shown(), ['a_complete.package', 'b_untranslated.package'])
        self.dialog.table.sortByColumn(3, Qt.SortOrder.AscendingOrder)
        self.assertEqual(self.shown(), ['b_untranslated.package', 'a_complete.package'])
        self.dialog.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
        self.assertEqual(self.shown(), ['b_untranslated.package', 'a_complete.package'])

        self.dialog.search.setText('A_COMP')
        self.assertEqual(self.shown(), ['a_complete.package'])
        self.dialog.search.setText('')
        self.dialog.status_filter.setCurrentIndex(self.dialog.status_filter.findData(STATUS_UNTRANSLATED))
        self.assertEqual(self.shown(), ['b_untranslated.package'])

        self.dialog.search.setText('nothing like this')
        self.assertEqual(self.dialog.message_title.text(), 'No matches')
        self.assertFalse(self.dialog.btn_open.isEnabled())

    def test_empty_and_error_states(self):
        self.assertEqual(self.dialog.message_title.text(), 'No folder scanned yet')
        self.dialog.search.setText('typing before the first scan')
        self.assertEqual(self.dialog.message_title.text(), 'No folder scanned yet')
        self.dialog.search.setText('')

        self.run_scan()
        self.assertEqual(self.dialog.message_title.text(), 'No packages found')

        self.dialog.set_folder(os.path.join(self.folder, 'missing'))
        self.dialog.scan()
        self.wait_for_scan()
        self.assertEqual(self.dialog.message_title.text(), 'The folder could not be scanned')
        self.assertTrue(self.dialog.message_hint.text())

    def test_cancel_shows_the_cancelled_state_and_scan_can_run_again(self):
        self.fill_folder()
        self.dialog.set_folder(self.folder)
        self.dialog.scan()
        self.dialog.cancel_scan()
        self.wait_for_scan()

        self.assertEqual(self.dialog.message_title.text(), 'Scan cancelled')
        self.assertEqual(self.dialog.model.rowCount(), 0)
        self.assertTrue(self.dialog.btn_scan.isEnabled())

        self.run_scan()
        self.assertEqual(self.dialog.model.rowCount(), 2)

    def test_cancel_after_the_work_is_done_does_not_leave_the_scanning_state(self):
        self.dialog.set_folder(self.folder)
        self.dialog.scan()
        handle = self.dialog.handle
        ended = []
        handle.finished.connect(ended.append)
        self.dialog.cancel_scan()
        handle.finished.emit(False)  # the task ended before the cancel reached it
        title = self.dialog.message_title.text()
        deadline = time.monotonic() + 20
        while len(ended) < 2 and time.monotonic() < deadline:  # let the real task end too
            QTest.qWait(10)

        self.assertEqual(title, 'Scan cancelled')

    def test_closing_the_dialog_cancels_the_scan(self):
        self.fill_folder()
        self.dialog.set_folder(self.folder)
        self.dialog.scan()
        handle = self.dialog.handle
        self.dialog.reject()

        self.assertTrue(handle.cancelled)
        self.wait_for_scan()

    def test_enter_and_double_click_open_the_selection(self):
        self.fill_folder()
        self.dialog.show()
        self.run_scan()
        first = os.path.join(self.folder, 'a_complete.package')
        second = os.path.join(self.folder, 'b_untranslated.package')

        self.assertFalse(self.dialog.btn_open.isEnabled())
        self.dialog.table.setFocus()
        self.dialog.table.selectAll()
        QTest.keyClick(self.dialog.table, Qt.Key.Key_Return)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.dialog.selected_paths, [first, second])

        self.dialog.show()
        self.dialog.table.clearSelection()
        self.dialog.table.selectRow(1)
        self.dialog.table.doubleClicked.emit(self.dialog.proxy.index(1, 0))
        self.assertEqual(self.dialog.selected_paths, [second])


class ModScanOpenTests(ModFolderTestCase):

    def setUp(self):
        super().setUp()
        app()
        for section, option, value in (
                ('interface', 'language', 'en_US'),
                ('translation', 'source', 'ENG_US'),
                ('translation', 'destination', 'VI_VN'),
        ):
            self.addCleanup(config.set_value, section, option, config.value(section, option))
            config.set_value(section, option, value)
        previous = app_state.packages_storage, app_state.dictionaries_storage
        app_state.set_packages_storage(PackagesStorage())
        app_state.set_dictionaries_storage(DictionariesStorage())
        self.addCleanup(app_state.set_dictionaries_storage, previous[1])
        self.addCleanup(app_state.set_packages_storage, previous[0])
        self.window = MainWindow()
        self.addCleanup(self.dispose_window)

    def dispose_window(self):
        # A window left alive keeps reacting to app-wide signals and timers in later tests.
        self.window.filter_timer.stop()
        self.window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def open_scan(self, result=QDialog.DialogCode.Rejected):
        """Open the dialog from the menu and close it at once with the given result."""
        # A MagicMock class attribute crashes PySide when it builds the dialog's meta object: use a function.
        with patch.object(ModScanDialog, 'exec', lambda _self: result):
            self.window.action_scan_mods.trigger()
        return self.window.findChildren(ModScanDialog)[-1]

    def wait_for_scan(self, dialog):
        deadline = time.monotonic() + 20
        while dialog.handle is not None:
            self.assertLess(time.monotonic(), deadline, 'scan did not finish')
            QTest.qWait(10)

    def test_menu_action_opens_the_selection_through_the_normal_load(self):
        first = self.write('first.package', {'ENG_US': ENGLISH}, instance=1)
        second = self.write('second.package', {'ENG_US': ENGLISH}, instance=2)
        with patch.object(MainWindow, 'load') as load:
            dialog = self.open_scan()
        load.assert_not_called()

        dialog.selected_paths = [first]
        with patch.object(MainWindow, 'load') as load:
            self.assertIs(self.open_scan(QDialog.DialogCode.Accepted), dialog)  # results are kept
        load.assert_called_once_with([first], added=False)

        app_state.packages_storage.load([first])
        self.assertEqual(len(app_state.packages_storage.model.items), 2)

        dialog.selected_paths = [second]
        with patch.object(MainWindow, 'load') as load:
            self.open_scan(QDialog.DialogCode.Accepted)
        load.assert_called_once_with([second], added=True)  # loaded work stays open

    def test_one_mod_opened_by_either_spelling_of_its_path_loads_once(self):
        mod = os.path.normpath(self.write('mod.package', {'ENG_US': ENGLISH}))
        storage = app_state.packages_storage
        storage.load([mod.replace(os.sep, '/')])  # what a file dialog returns
        storage.model.items[0].translate = 'typed'

        storage.load([mod, mod], added=True)  # what the mod scan passes; a bundle can list a file twice
        if os.name == 'nt':
            storage.load([mod.upper()], added=True)

        self.assertEqual([package.name for package in storage.packages], ['mod'])
        self.assertEqual([item.translate for item in storage.model.items], ['typed', 'Good night'])
        if os.name == 'nt':
            upper_folder = os.path.join(os.path.dirname(mod).upper(), 'mod.package')
            self.assertEqual(Container(upper_folder).key, Container(mod).key)

    def test_reopening_scans_again(self):
        self.write('mod.package', {'ENG_US': ENGLISH})
        dialog = self.open_scan()
        dialog.set_folder(self.folder)
        dialog.scan()
        self.wait_for_scan(dialog)
        self.assertEqual(dialog.model.rows[0].status, STATUS_UNTRANSLATED)

        self.write('mod.package', {'ENG_US': ENGLISH, 'VI_VN': {1: 'Xin ch\u00e0o', 2: 'Ng\u1ee7 ngon'}})
        self.open_scan()
        self.wait_for_scan(dialog)

        self.assertEqual(dialog.model.rows[0].status, STATUS_COMPLETE)

    def test_dialog_with_a_running_scan_is_not_deleted_until_it_finishes(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def blocked(_token, _reporter, _request):
            entered.set()
            release.wait(5)
            return ()

        with patch('windows.mod_scan_dialog.scan_mod_folder_task', blocked):
            old = self.open_scan()
            old.set_folder(self.folder)
            old.scan()
            deadline = time.monotonic() + 5
            while not entered.is_set() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(entered.is_set())  # cancelled before it starts, it could finish during the reopen
            old.reject()
            config.set_value('translation', 'destination', 'FRE_FR')
            new = self.open_scan()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.assertIsNot(new, old)
        self.assertTrue(shiboken6.isValid(old))
        release.set()
        self.wait_for_scan(old)
        # The slot that deletes it is queued separately from the one that clears the handle.
        deadline = time.monotonic() + 5
        while shiboken6.isValid(old) and time.monotonic() < deadline:
            QTest.qWait(10)
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(shiboken6.isValid(old))

    def open_rows(self, *names, before_open=None):
        """Scan, select the named rows and open them, then wait for the message about the paired files."""
        def run(dialog):
            dialog.set_folder(self.folder)
            dialog.scan()
            self.wait_for_scan(dialog)
            if before_open:
                before_open()
            for row in range(dialog.proxy.rowCount()):
                if dialog.proxy.index(row, 0).data() in names:
                    dialog.table.selectionModel().select(
                        dialog.proxy.index(row, 0),
                        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
            dialog.open_selected()
            return dialog.result()

        undo.clean()
        app_state.dictionaries_storage.load()
        messages = []
        window_signals.message.connect(messages.append)
        self.addCleanup(window_signals.message.disconnect, messages.append)
        information = patch.object(main_window.QMessageBox, 'information', lambda *_args: None)
        information.start()
        self.addCleanup(information.stop)
        with patch.object(ModScanDialog, 'exec', run):
            self.window.action_scan_mods.trigger()
        return messages

    def wait_for_message(self, messages):
        deadline = time.monotonic() + 20
        while not messages:
            self.assertLess(time.monotonic(), deadline, 'no message about the paired translations')
            QTest.qWait(10)

    def rows(self):
        return {item.source: (item.translate, item.flag) for item in app_state.packages_storage.model.items}

    def test_opening_a_paired_mod_fills_it_from_the_translation_packages(self):
        self.write('first.package', {'ENG_US': {1: 'Hello there', 2: 'Good night'}}, instance=1)
        self.write('translation.package', {'VI_VN': {1: 'Xin ch\u00e0o'}}, instance=1)
        self.write('second.package', {'ENG_US': {3: 'See you'}}, instance=2)
        self.write('1_second_VI_VN.package', {'ENG_US': {3: 'H\u1eb9n g\u1eb7p l\u1ea1i'}}, instance=2)

        messages = self.open_rows('first.package', 'second.package')
        self.wait_for_message(messages)

        self.assertEqual(self.rows(), {
            'Hello there': ('Xin ch\u00e0o', FLAG_PROGRESS),
            'Good night': ('Good night', FLAG_UNVALIDATED),
            'See you': ('H\u1eb9n g\u1eb7p l\u1ea1i', FLAG_PROGRESS),
        })
        self.assertEqual(messages, ['Filled 2 strings from paired translations.'])

        undo.restore()  # one step undoes the whole fill
        self.assertEqual(self.rows()['Hello there'], ('Hello there', FLAG_UNVALIDATED))
        self.assertEqual(self.rows()['See you'], ('See you', FLAG_UNVALIDATED))
        self.assertFalse(undo.available)

    def test_opening_a_mod_fills_it_from_an_unmarked_english_slot_translation(self):
        self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'See you'}})
        self.write('mod viet hoa.package', {'ENG_US': {1: 'Xin chào bạn', 2: 'Ngủ ngon', 3: 'See you later'}})

        messages = self.open_rows('mod.package')
        self.wait_for_message(messages)

        self.assertEqual({source: value[0] for source, value in self.rows().items()},
                         {'Hello there': 'Xin chào bạn', 'Good night': 'Ngủ ngon', 'See you': 'See you'})
        self.assertEqual(messages, ['Filled 2 strings from paired translations.'])

    def test_opening_a_mod_fills_shared_accents_from_a_vietnamese_file(self):
        self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'Bread'}})
        self.write('mod viet hoa.package', {'ENG_US': {1: 'Xin chào bạn', 2: 'Ngủ ngon', 3: 'Bánh Mì'}})

        self.wait_for_message(self.open_rows('mod.package'))

        self.assertEqual(self.rows()['Bread'], ('Bánh Mì', FLAG_PROGRESS))

    def test_vietnamese_in_the_source_slot_of_the_opened_mod_is_kept(self):
        self.write('saved.package', {'ENG_US': {1: 'Xin chào bạn', 2: 'Ngủ ngon', 3: 'See you'}})
        self.write('older.package', {'VI_VN': {1: 'bản cũ', 3: 'Hẹn gặp lại'}})

        messages = self.open_rows('saved.package')
        self.wait_for_message(messages)

        self.assertEqual({source: value[0] for source, value in self.rows().items()},
                         {'Xin chào bạn': 'Xin chào bạn', 'Ngủ ngon': 'Ngủ ngon', 'See you': 'Hẹn gặp lại'})

    def test_unaccented_text_and_old_english_are_filled_for_review(self):
        self.write('mod.package', {'ENG_US': {1: 'Ghost', 2: 'Good night, all'}})
        self.write('1_mod_VI_VN.package', {'VI_VN': {1: 'Con ma', 2: 'Good night'}})

        messages = self.open_rows('mod.package')
        self.wait_for_message(messages)

        self.assertEqual(self.rows(), {
            'Ghost': ('Con ma', FLAG_PROGRESS),
            'Good night, all': ('Good night', FLAG_PROGRESS),
        })

    def test_english_slot_translation_is_filled_when_the_source_language_is_not_english(self):
        config.set_value('translation', 'source', 'FRE_FR')  # setUp restores it
        self.write('mod.package', {'FRE_FR': {1: 'Bonjour'}})
        self.write('1_mod_VI_VN.package', {'ENG_US': {1: 'Xin chào'}})

        messages = self.open_rows('mod.package')
        self.wait_for_message(messages)

        self.assertEqual(self.rows(), {'Bonjour': ('Xin chào', FLAG_PROGRESS)})
        self.assertEqual(messages, ['Filled 1 strings from paired translations.'])

    def test_paired_translations_never_replace_an_existing_translation(self):
        mod = self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'See you'},
                                         'VI_VN': {1: 'own text'}})
        self.write('translation.package', {'VI_VN': {1: 'bản khác', 2: 'bản khác', 3: 'được ghép'}})
        app_state.packages_storage.load([mod])
        edited = next(item for item in app_state.packages_storage.model.items if item.source == 'Good night')
        edited.translate, edited.flag = 'typed by hand', FLAG_VALIDATED

        messages = self.open_rows('mod.package')
        self.wait_for_message(messages)

        self.assertEqual({source: value[0] for source, value in self.rows().items()},
                         {'Hello there': 'own text', 'Good night': 'typed by hand', 'See you': 'được ghép'})

    def test_vanished_and_damaged_paired_files_are_named_and_the_mod_still_opens(self):
        self.write('mod.package', {'ENG_US': {1: 'Hello there', 2: 'Good night', 3: 'See you'}})
        vanished = self.write('vanished.package', {'VI_VN': {1: 'one'}})
        damaged = self.write('damaged.package', {'VI_VN': {2: 'two'}})
        self.write('good.package', {'VI_VN': {3: 'thứ ba'}})

        def break_files():
            os.remove(vanished)
            with open(damaged, 'wb') as fp:
                fp.write(b'broken')

        messages = self.open_rows('mod.package', before_open=break_files)
        self.wait_for_message(messages)

        self.assertEqual({source: value[0] for source, value in self.rows().items()},
                         {'Hello there': 'Hello there', 'Good night': 'Good night', 'See you': 'thứ ba'})
        self.assertEqual(len(messages), 1)
        self.assertIn('Filled 1 strings', messages[0])
        self.assertIn('vanished.package', messages[0])
        self.assertIn('damaged.package', messages[0])

    def test_cancelled_load_says_the_translations_were_not_filled(self):
        self.write('mod.package', {'ENG_US': ENGLISH})
        self.write('translation.package', {'VI_VN': {1: 'one'}})

        messages = self.open_rows('mod.package')
        app_state.packages_storage.close()  # cancels the load that is still waiting to start
        self.wait_for_message(messages)

        self.assertEqual(app_state.packages_storage.model.items, [])
        self.assertEqual(len(messages), 1)
        self.assertIn('translation.package', messages[0])

if __name__ == '__main__':
    unittest.main()
