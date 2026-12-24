# -*- coding: utf-8 -*-

import re
import unittest
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice

import resource_rc  # noqa: F401


QSS = (Path(__file__).resolve().parents[1] / 'resources' / 'theme.qss').read_text(encoding='utf-8')


class ThemeTests(unittest.TestCase):

    def test_compiled_stylesheet_matches_theme_qss(self):
        file = QFile(':/theme.qss')
        self.assertTrue(file.open(QIODevice.OpenModeFlag.ReadOnly))
        compiled = bytes(file.readAll()).decode('utf-8').replace('\r\n', '\n')
        file.close()

        self.assertEqual(
            compiled, QSS,
            'regenerate with: pyside6-rcc resources/resource.qrc -o resource_rc.py',
        )

    def test_no_radius_is_so_large_that_qt_draws_square_corners(self):
        radii = [int(value) for value in re.findall(r'border-radius:\s*(\d+)px', QSS)]

        self.assertLessEqual(max(radii), 20)


if __name__ == '__main__':
    unittest.main()
