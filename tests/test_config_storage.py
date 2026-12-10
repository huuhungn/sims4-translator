# -*- coding: utf-8 -*-

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from singletons.config import ConfigManager


class ConfigStorageTests(unittest.TestCase):

    @staticmethod
    def __set_meipass(path):
        sentinel = object()
        previous = getattr(sys, '_MEIPASS', sentinel)
        setattr(sys, '_MEIPASS', str(path))
        return sentinel, previous

    @staticmethod
    def __restore_meipass(sentinel, previous):
        if previous is sentinel:
            delattr(sys, '_MEIPASS')
        else:
            setattr(sys, '_MEIPASS', previous)

    def test_fresh_config_is_saved_to_user_config_directory(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_root = root / 'app'
            app_root.mkdir()
            user_config_dir = root / 'userdata'
            sentinel, previous = self.__set_meipass(app_root)
            try:
                os.chdir(root)
                with patch.dict(os.environ, {'SIMS4_TRANSLATOR_CONFIG_DIR': str(user_config_dir)}):
                    manager = ConfigManager()
            finally:
                os.chdir(cwd)
                self.__restore_meipass(sentinel, previous)

            self.assertEqual(Path(manager.config_file), user_config_dir / 'config.xml')
            self.assertTrue((user_config_dir / 'config.xml').exists())
            self.assertEqual(manager.value('translation', 'source'), 'ENG_US')
            self.assertEqual(manager.value('translation', 'destination'), 'VI_VN')

    def test_legacy_prefs_config_migrates_to_user_config_without_overwriting_legacy(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_root = root / 'app'
            other_cwd = root / 'cwd'
            prefs = app_root / 'prefs'
            prefs.mkdir(parents=True)
            other_cwd.mkdir()
            legacy = prefs / 'config.xml'
            legacy.write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<config>\n'
                '  <translation><source>ENG_US</source><destination>RUS_RU</destination></translation>\n'
                '  <api><deepl_key>sample:fx</deepl_key></api>\n'
                '</config>\n',
                encoding='utf-8'
            )

            user_config_dir = root / 'userdata'
            sentinel, previous = self.__set_meipass(app_root)
            try:
                os.chdir(other_cwd)
                with patch.dict(os.environ, {'SIMS4_TRANSLATOR_CONFIG_DIR': str(user_config_dir)}):
                    manager = ConfigManager()
                    manager.save()
            finally:
                os.chdir(cwd)
                self.__restore_meipass(sentinel, previous)

            self.assertEqual(manager.value('translation', 'destination'), 'RUS_RU')
            self.assertEqual(manager.value('api', 'deepl_key'), 'sample:fx')
            self.assertTrue((user_config_dir / 'config.xml').exists())
            self.assertIn('<destination>RUS_RU</destination>', legacy.read_text(encoding='utf-8'))

    def test_legacy_prefs_config_uses_app_bundle_not_current_working_directory(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_root = root / 'app'
            cwd_root = root / 'cwd'
            (app_root / 'prefs').mkdir(parents=True)
            (cwd_root / 'prefs').mkdir(parents=True)
            (app_root / 'prefs' / 'config.xml').write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<config>\n'
                '  <translation><source>ENG_US</source><destination>SPA_ES</destination></translation>\n'
                '</config>\n',
                encoding='utf-8',
            )
            (cwd_root / 'prefs' / 'config.xml').write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<config>\n'
                '  <translation><source>ENG_US</source><destination>UKR_UA</destination></translation>\n'
                '</config>\n',
                encoding='utf-8',
            )

            sentinel, previous = self.__set_meipass(app_root)
            try:
                os.chdir(cwd_root)
                with patch.dict(os.environ, {'SIMS4_TRANSLATOR_CONFIG_DIR': str(root / 'userdata')}):
                    manager = ConfigManager()
            finally:
                os.chdir(cwd)
                self.__restore_meipass(sentinel, previous)

            self.assertEqual(manager.value('translation', 'destination'), 'SPA_ES')

    def test_save_does_not_create_repo_prefs_config_when_user_config_is_available(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_root = root / 'app'
            app_root.mkdir()
            user_config_dir = root / 'userdata'
            sentinel, previous = self.__set_meipass(app_root)
            try:
                os.chdir(root)
                with patch.dict(os.environ, {'SIMS4_TRANSLATOR_CONFIG_DIR': str(user_config_dir)}):
                    manager = ConfigManager()
                    manager.set_value('api', 'deepl_key', 'sample:fx')
                    manager.save()
            finally:
                os.chdir(cwd)
                self.__restore_meipass(sentinel, previous)

            self.assertFalse((root / 'prefs' / 'config.xml').exists())
            self.assertIn('sample:fx', (user_config_dir / 'config.xml').read_text(encoding='utf-8'))

    def __manager_in(self, root: Path) -> ConfigManager:
        app_root = root / 'app'
        app_root.mkdir(exist_ok=True)
        cwd = os.getcwd()
        sentinel, previous = self.__set_meipass(app_root)
        try:
            os.chdir(root)
            with patch.dict(os.environ, {'SIMS4_TRANSLATOR_CONFIG_DIR': str(root / 'userdata')}):
                return ConfigManager()
        finally:
            os.chdir(cwd)
            self.__restore_meipass(sentinel, previous)

    def test_api_values_stay_strings_after_reload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manager = self.__manager_in(root)
            manager.set_value('api', 'openai_key', '0123456789')
            manager.set_value('api', 'gemini_model', 'true')
            manager.set_value('api', 'ollama_enabled', True)
            manager.save()

            reloaded = self.__manager_in(root)

            self.assertEqual(reloaded.value('api', 'openai_key'), '0123456789')
            self.assertEqual(reloaded.value('api', 'gemini_model'), 'true')
            self.assertIs(reloaded.value('api', 'ollama_enabled'), True)

    def test_save_replaces_config_without_leaving_temp_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manager = self.__manager_in(root)
            manager.set_value('api', 'deepl_key', 'first:fx')
            manager.save()
            manager.set_value('api', 'deepl_key', 'second:fx')
            manager.save()

            config_dir = root / 'userdata'
            self.assertEqual([p.name for p in config_dir.iterdir()], ['config.xml'])
            self.assertIn('second:fx', (config_dir / 'config.xml').read_text(encoding='utf-8'))

    def test_failed_save_keeps_previous_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manager = self.__manager_in(root)
            manager.set_value('api', 'deepl_key', 'kept:fx')
            manager.save()
            manager.set_value('api', 'deepl_key', 'lost:fx')

            with patch('singletons.config.os.replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    manager.save()

            config_dir = root / 'userdata'
            self.assertEqual([p.name for p in config_dir.iterdir()], ['config.xml'])
            self.assertIn('kept:fx', (config_dir / 'config.xml').read_text(encoding='utf-8'))

    def test_save_retries_when_config_is_briefly_locked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manager = self.__manager_in(root)
            manager.set_value('api', 'deepl_key', 'retried:fx')
            real_replace = os.replace
            calls = []

            def flaky_replace(src, dst):
                calls.append(dst)
                if len(calls) < 3:
                    raise PermissionError('locked by scanner')
                return real_replace(src, dst)

            with patch('singletons.config.os.replace', side_effect=flaky_replace), \
                    patch('singletons.config.time.sleep'):
                manager.save()

            config_dir = root / 'userdata'
            self.assertEqual(len(calls), 3)
            self.assertEqual([p.name for p in config_dir.iterdir()], ['config.xml'])
            self.assertIn('retried:fx', (config_dir / 'config.xml').read_text(encoding='utf-8'))

    def test_corrupt_config_is_kept_before_defaults_are_written(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / 'userdata'
            config_dir.mkdir()
            (config_dir / 'config.xml').write_text('<config><api><deepl_key>saved:fx', encoding='utf-8')

            manager = self.__manager_in(root)

            self.assertEqual(manager.value('api', 'deepl_key'), '')
            copies = list(config_dir.glob('config.xml.corrupt-*'))
            self.assertEqual(len(copies), 1)
            self.assertIn('saved:fx', copies[0].read_text(encoding='utf-8'))

    def test_corrupt_config_copy_failure_does_not_block_startup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / 'userdata'
            config_dir.mkdir()
            (config_dir / 'config.xml').write_text('<config><api>', encoding='utf-8')

            with patch('singletons.config.shutil.copyfile', side_effect=PermissionError('locked')):
                manager = self.__manager_in(root)

            self.assertEqual(manager.value('translation', 'source'), 'ENG_US')


if __name__ == '__main__':
    unittest.main()
