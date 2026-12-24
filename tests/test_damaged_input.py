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
from utils.task_runner import CancellationToken, CancelledTask
from windows import translate_dialog
from windows.translate_dialog import TranslationChunkRequest, TranslationItemSnapshot, translate_chunk_task

RID = ResourceID(group=0, instance=1, type=0x220557DA)


def table(count, body=b''):
    return b'STBL' + struct.pack('<HBQ2xI', 5, 0, count, 0) + body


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

    def test_package_with_an_impossible_index_count_has_no_resources(self):
        def change(data):
            struct.pack_into('<I', data, 36, 0xFFFFFFFF)
            return data

        with DbpfPackage.read(self.package(change)) as dbfile:
            self.assertEqual(list(dbfile.search_stbl()), [])

    def test_cut_package_has_no_resources(self):
        with DbpfPackage.read(self.package(lambda data: data[:-20])) as dbfile:
            self.assertEqual(list(dbfile.search_stbl()), [])

    def test_oversized_zlib_resource_is_refused(self):
        with DbpfPackage.read(self.package()) as dbfile:
            resource = dbfile[RID]
            with patch('packer.dbpf.MAX_RESOURCE_SIZE', 4), self.assertRaises(ValueError):
                resource.content

    def test_ref_pack_with_an_impossible_size_is_refused(self):
        with self.assertRaises(ValueError):
            decode_ref_pack(b'\x90\xfb\xff\xff\xff\xff\xfc')

    def test_ref_pack_at_the_best_possible_ratio_is_read(self):
        data = b'\x10\xfb' + (1 + 1028).to_bytes(3, 'big') + b'\xfd' + b'a' + b'\xcc\x00\x00\xff' + b'\xfc'
        self.assertEqual(bytes(decode_ref_pack(data)), b'a' * 1029)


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

    def test_page_without_a_translation_is_an_error(self):
        self.assertEqual(self.ask('<html>consent page</html>').status_code, 502)


if __name__ == '__main__':
    unittest.main()
