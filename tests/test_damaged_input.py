# -*- coding: utf-8 -*-

import io
import os
import struct
import tempfile
import threading
import time
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import patch

from packer.dbpf import DbpfPackage, decode_ref_pack
from packer.resource import ResourceID
from packer.stbl import Stbl
from singletons.translator import Response, translator
from storages.package_tasks import (
    DictionarySnapshot,
    FinalizePackageRequest,
    PackageLoadRequest,
    finalize_package_task,
    load_packages_task,
)
from storages.packages import PackagesStorage
from utils.app_logging import LOGGER_NAME
from utils.task_runner import CancellationToken, CancelledTask
from windows import translate_dialog
from windows.options_dialog import DictWorker
from windows.translate_dialog import TranslationChunkRequest, TranslationItemSnapshot, translate_chunk_task

RID = ResourceID(group=0, instance=1, type=0x220557DA)


def table(count, body=b''):
    return b'STBL' + struct.pack('<HBQ2xI', 5, 0, count, 0) + body


class SilentReporter:

    def progress(self, *_args):
        pass


class DamagedInputTests(unittest.TestCase):

    def package(self, change=lambda data: data):
        handle, path = tempfile.mkstemp(suffix='.package')
        os.close(handle)
        self.addCleanup(os.remove, path)
        stbl = Stbl(RID)
        stbl.add(1, 'Hello')
        with DbpfPackage.write(path) as dbfile:
            dbfile.put(RID, stbl.binary)
        with open(path, 'rb') as fp:
            data = change(bytearray(fp.read()))
        with open(path, 'wb') as fp:
            fp.write(data)
        return path

    def test_string_table_with_an_impossible_count_is_refused_at_once(self):
        started = time.monotonic()
        with self.assertRaises(ValueError):
            Stbl(RID, table(2 ** 40)).strings
        self.assertLess(time.monotonic() - started, 1)

    def test_cut_string_is_refused(self):
        with self.assertRaises(ValueError):
            Stbl(RID, table(1, struct.pack('<IBH', 1, 0, 10) + b'short')).strings

    def test_empty_strings_are_read(self):
        body = b''.join(struct.pack('<IBH', key, 0, 0) for key in (1, 2))
        self.assertEqual(Stbl(RID, table(2, body)).strings, {1: '', 2: ''})

    def test_intact_package_is_read(self):
        with DbpfPackage.read(self.package()) as dbfile:
            self.assertEqual(Stbl(RID, dbfile[RID].content).strings, {1: 'Hello'})

    def test_index_entry_longer_than_the_file_is_refused(self):
        def change(data):
            index_pos = struct.unpack_from('<I', data, 64)[0]
            struct.pack_into('<I', data, index_pos + 24, 0xFFFFFFFF)
            return data

        with DbpfPackage.read(self.package(change)) as dbfile:
            with self.assertRaisesRegex(ValueError, 'Damaged resource'):
                dbfile[RID].content

    def test_file_that_cannot_be_opened_does_not_stop_the_others(self):
        good = self.package()
        folder = tempfile.mkdtemp(suffix='.package')  # opening it fails with an OSError, like a locked file
        self.addCleanup(os.rmdir, folder)

        result = load_packages_task(CancellationToken(), SilentReporter(), PackageLoadRequest(
            files=(folder, good),
            existing_package_keys=(),
            existing_record_keys=(),
            dictionaries=DictionarySnapshot(),
            strong_dictionary=False,
            group_original=True,
            group_highbit=False,
            file_message_template='{}',
        ))

        self.assertEqual(len(result.loaded), 1)
        self.assertEqual(len(result.damaged), 1)

    def test_package_with_an_impossible_index_count_is_refused(self):
        def change(data):
            struct.pack_into('<I', data, 36, 0xFFFFFFFF)
            return data

        with DbpfPackage.read(self.package(change)) as dbfile, self.assertRaises(ValueError):
            dbfile.search_stbl()

    def test_cut_package_is_refused(self):
        with DbpfPackage.read(self.package(self.cut)) as dbfile, self.assertRaises(ValueError):
            dbfile.search_stbl()

    def test_package_cut_before_its_index_is_refused(self):
        with DbpfPackage.read(self.package(lambda data: data[:100])) as dbfile, self.assertRaises(ValueError):
            dbfile.search_stbl()

    @staticmethod
    def cut(data):
        return data[:-20]

    def test_unreadable_zlib_data_is_a_value_error(self):
        def change(data):
            data[96:100] = b'\xff' * 4
            return data

        with DbpfPackage.read(self.package(change)) as dbfile, self.assertRaises(ValueError):
            dbfile[RID].content

    def test_damaged_file_does_not_stop_the_other_files(self):
        files = self.package(), self.package(self.cut), self.package()
        request = PackageLoadRequest(files, (), (), DictionarySnapshot(), False, True, False, '{}')
        result = load_packages_task(CancellationToken(), SilentReporter(), request)
        self.assertEqual([package.path for package in result.packages], [files[0], files[2]])
        self.assertEqual(len(result.damaged), 1)
        self.assertIn(os.path.splitext(os.path.basename(files[1]))[0], result.damaged[0])

    def test_failed_save_with_backup_keeps_the_package(self):
        path = self.package(self.cut)
        with open(path, 'rb') as fp:
            before = fp.read()
        with self.assertRaises(ValueError):
            finalize_package_task(CancellationToken(), SilentReporter(),
                                  FinalizePackageRequest(path, path, (), True, 'ENG_US', ''))
        with open(path, 'rb') as fp:
            self.assertEqual(fp.read(), before)
        self.assertFalse(os.path.exists(path + '.backup') or os.path.exists(path + '.tmp'))

    def test_later_saves_keep_only_the_first_and_the_latest_backup(self):
        path = self.package()
        with open(path, 'rb') as fp:
            before = fp.read()
        for _ in range(3):
            with open(path, 'rb') as fp:
                latest = fp.read()
            finalize_package_task(CancellationToken(), SilentReporter(),
                                  FinalizePackageRequest(path, path, (), True, 'ENG_US', ''))
        with open(path + '.backup', 'rb') as fp:
            self.assertEqual(fp.read(), before)
        with open(path + '.backup2', 'rb') as fp:
            self.assertEqual(fp.read(), latest)
        self.assertFalse(os.path.exists(path + '.backup3'))

    def test_damaged_binary_import_is_reported(self):
        path = self.package() + '.binary'
        with open(path, 'wb') as fp:
            fp.write(b'STBL\x05\x00\x00' + b'\xff' * 30)
        with self.assertRaises(ValueError):
            PackagesStorage.read_binary(path)

    def test_damaged_stbl_file_is_reported(self):
        path = os.path.splitext(self.package())[0] + '.stbl'
        with open(path, 'wb') as fp:
            fp.write(b'STBL\x05\x00\x00' + b'\xff' * 30)
        request = PackageLoadRequest((path,), (), (), DictionarySnapshot(), False, True, False, '{}')
        result = load_packages_task(CancellationToken(), SilentReporter(), request)
        self.assertEqual((len(result.damaged), result.empty), (1, ()))

    def test_dictionary_worker_always_reports_the_end(self):
        path = self.package(self.cut)
        worker = DictWorker(SimpleNamespace(file_source=path, file_dest=path, dictionary='test'))
        ended = []
        worker.signals.finished.connect(lambda: ended.append(True))
        with self.assertLogs(LOGGER_NAME, 'ERROR'):
            worker.run()
        self.assertEqual(ended, [True])

    def test_oversized_zlib_resource_is_refused(self):
        with DbpfPackage.read(self.package()) as dbfile:
            resource = dbfile[RID]
            with patch('packer.dbpf.MAX_RESOURCE_SIZE', 4), self.assertRaises(ValueError):
                resource.content

    def test_ref_pack_with_an_impossible_size_is_refused(self):
        with self.assertRaises(ValueError):
            decode_ref_pack(b'\x90\xfb\xff\xff\xff\xff\xfc')

    def test_ref_pack_at_the_best_possible_ratio_is_read(self):
        size = 1 + 1028 * 200
        data = b'\x10\xfb' + size.to_bytes(3, 'big') + b'\xfda' + b'\xcc\x00\x00\xff' * 200 + b'\xfc'
        self.assertEqual(bytes(decode_ref_pack(data)), b'a' * size)


class RateLimitTests(unittest.TestCase):

    request = TranslationChunkRequest('Google', (TranslationItemSnapshot(0, 'Hello'),))

    def test_rate_limited_request_is_sent_again(self):
        answers = [Response(429, 'busy'), Response(200, 'Bonjour')]
        with patch.object(translate_dialog, 'RATE_LIMIT_WAITS', (0, 0)), \
                patch.object(translate_dialog.translator, 'translate', side_effect=answers) as translate:
            result = translate_chunk_task(CancellationToken(), None, self.request)
        self.assertEqual((translate.call_count, result.translations[0].text), (2, 'Bonjour'))

    def test_lasting_rate_limit_is_reported(self):
        with patch.object(translate_dialog, 'RATE_LIMIT_WAITS', (0, 0)), \
                patch.object(translate_dialog.translator, 'translate', return_value=Response(429, 'busy')) as translate:
            result = translate_chunk_task(CancellationToken(), None, self.request)
        self.assertEqual((translate.call_count, result.error), (3, 'busy'))

    def test_cancel_ends_the_wait(self):
        token = CancellationToken()
        threading.Timer(0.1, token.cancel).start()
        started = time.monotonic()
        with patch.object(translate_dialog.translator, 'translate', return_value=Response(429, 'busy')), \
                self.assertRaises(CancelledTask):
            translate_chunk_task(token, None, self.request)
        self.assertLess(time.monotonic() - started, 3)


class GoogleTests(unittest.TestCase):

    def ask(self, page):
        answer = SimpleNamespace(status_code=200, content=page.encode('utf-8'))
        with patch('singletons.translator.languages', SimpleNamespace(destination=SimpleNamespace(google='vi'))), \
                patch('singletons.translator.requests.get', return_value=answer) as get:
            response = translator._Translator__google('Hello')
        self.assertTrue(get.call_args.args[0].startswith('https://'))
        return response

    def test_translation_is_read_from_the_page(self):
        self.assertEqual(self.ask('<div class="result-container">A &amp; B</div>'), (200, 'A & B'))

    def test_empty_translation_is_an_error(self):
        self.assertEqual(self.ask('<div class="result-container"> </div>').status_code, 502)

    def test_page_without_a_translation_is_an_error(self):
        self.assertEqual(self.ask('<html>consent page</html>').status_code, 502)


if __name__ == '__main__':
    unittest.main()
