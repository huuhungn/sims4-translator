# -*- coding: utf-8 -*-
"""Render the main surfaces and check that their texts can be, and are, translated."""

import os
import unittest
import xml.etree.ElementTree as ElementTree
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QAbstractButton, QApplication, QGroupBox, QLabel, QLineEdit, QTabWidget

from main import load_application_fonts
from scripts import visual_i18n_smoke as smoke
from singletons.interface import interface
from singletons.state import app_state
from themes.stylesheet import stylesheet
from utils.constants import COLUMN_MAIN_FLAG
from utils.task_runner import TaskProgress
from windows.edit_dialog import EditDialog
from windows.export_dialog import ExportDialog
from windows.import_dialog import ImportDialog
from windows.main_window import MainWindow
from windows.options_dialog import OptionsDialog
from windows.release_validation_dialog import ReleaseValidationDialog
from windows.translate_dialog import TranslateDialog


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def catalog() -> set:
    root = ElementTree.parse(smoke.ROOT / 'prefs' / 'interface' / 'english.xml').getroot()
    return {
        (context.get('name'), item.findtext('source'))
        for context in root.findall('context')
        for item in context.findall('string')
    }


class _Handle:

    def __init__(self, job_id: int) -> None:
        self.job_id = job_id
        self.name = f'job {job_id}'

    def cancel(self) -> None:
        pass


class _Error:
    message = 'boom'


def exercise_surfaces() -> list:
    records = smoke.configure_synthetic_workspace()

    window = MainWindow()
    window.resize(1365, 768)
    window.show()
    window.update_proxy()
    for record in records[:5]:
        window.update_inspector_item(record)
    window.toggle_selection_preview()
    window.toggle_selection_preview()
    for index in range(window.advanced_search_mode.count()):
        window.advanced_search_mode.setCurrentIndex(index)

    drawer = window.job_drawer
    drawer.set_expanded(True)
    for job_id in (1, 2, 3):
        handle = _Handle(job_id)
        drawer.task_started(handle)
        drawer.task_progress(handle, TaskProgress(1, 2, ''))
        if job_id == 3:
            drawer.task_error(handle, _Error())
        else:
            drawer.task_finished(handle, cancelled=job_id == 2)
    drawer.start_legacy('', 2)
    drawer.finish_legacy()

    edit = EditDialog(window)
    edit.prepare(records[2])
    translate = TranslateDialog(window)
    with smoke.options_without_network_refresh():
        options = OptionsDialog(window)
    export = ExportDialog(window)
    imports = ImportDialog(window)
    release = ReleaseValidationDialog(smoke.validation_report(records), parent=window)

    widgets = [window, edit, translate, options, export, imports, release]
    for widget in widgets:
        widget.show()
    app().processEvents()
    return widgets


def shown_texts(root):
    for widget in root.findChildren(QLabel) + root.findChildren(QAbstractButton):
        yield widget.text()
    for field in root.findChildren(QLineEdit):
        yield field.placeholderText()
    for group in root.findChildren(QGroupBox):
        yield group.title()
    for tabs in root.findChildren(QTabWidget):
        for index in range(tabs.count()):
            yield tabs.tabText(index).rsplit(' (', 1)[0]


class InterfaceCoverageTests(unittest.TestCase):

    maxDiff = None

    def test_looked_up_texts_are_in_the_catalog_and_shown_texts_are_translated(self):
        app()
        # MainWindow publishes its table view and is deleted below; later tests must not see it.
        self.addCleanup(app_state.set_tableview, app_state.tableview)
        looked_up = set()
        real_text = interface.text

        def spy(context, source):
            looked_up.add((context, source))
            return real_text(context, source)

        known = catalog()
        with smoke.active_interface('pseudo'):
            interface.text = spy
            try:
                widgets = exercise_surfaces()
                # The status badges are painted, so no widget holds their text.
                with patch('widgets.delegate.interface') as badges:
                    badges.text.side_effect = real_text
                    # Tall enough for one painted row of every status.
                    widgets[0].job_drawer.set_expanded(False)
                    widgets[0].resize(1365, 1300)
                    app().processEvents()
                    widgets[0].grab()
                # Pseudo translations are wrapped in [[ ]], so a bare catalog source was never translated.
                sources = {source for _context, source in known if len(source) > 2}
                # Provider names are shown as they are.
                sources -= {'DeepL', 'Gemini', 'Ollama', 'OpenAI-compatible', 'token', 'Token'}
                untranslated = sorted({text for root in widgets for text in shown_texts(root) if text in sources})
                smoke.close_widgets((str(index), widget) for index, widget in enumerate(widgets))
            finally:
                del interface.text

        # Pack names come from the expansion list and are not interface strings.
        missing = sorted(
            (context, source) for context, source in looked_up - known
            if not (context == 'OptionsDialog' and source.startswith(('The Sims', 'BASE GAME')))
        )
        self.assertEqual(missing, [], 'looked up in code, missing from english.xml')
        self.assertEqual(untranslated, [], 'shown without being translated')
        painted = {call.args for call in badges.text.call_args_list}
        for status in ('Untranslated', 'Needs review', 'Approved', 'Draft', 'Edited'):
            self.assertIn(('Status', status), painted)

    def test_language_switch_updates_the_search_modes_and_every_status_badge_fits(self):
        self.addCleanup(app().setStyleSheet, app().styleSheet())
        self.addCleanup(app_state.set_tableview, app_state.tableview)
        load_application_fonts()
        app().setStyleSheet(stylesheet())
        smoke.configure_synthetic_workspace()
        window = MainWindow()
        window.show()
        app().processEvents()
        mode = window.advanced_search_mode
        values = [mode.itemData(i) for i in range(mode.count())]
        metrics = QFontMetrics(window.tableview.font())
        room = window.tableview.columnWidth(COLUMN_MAIN_FLAG) - 16  # the badge keeps 8 px on each side
        cut = []
        for path in sorted((smoke.ROOT / 'prefs' / 'interface').glob('*.xml')):
            with smoke.active_interface(path.stem):
                window.retranslate()
                self.assertEqual(mode.itemText(1), interface.text('SearchMode', 'Contains'), path.stem)
                for status in ('Untranslated', 'Needs review', 'Approved', 'Draft', 'Edited'):
                    text = interface.text('Status', status)
                    if metrics.horizontalAdvance(text) > room:
                        cut.append((path.stem, text, metrics.horizontalAdvance(text), room))
        self.assertEqual([mode.itemData(i) for i in range(mode.count())], values)
        self.assertEqual(cut, [])
        smoke.close_widgets((('main', window),))


if __name__ == '__main__':
    unittest.main()
