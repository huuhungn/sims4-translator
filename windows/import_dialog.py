# -*- coding: utf-8 -*-

import errno
import os
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog

from .ui.import_dialog import Ui_ImportDialog

from singletons.config import config
from singletons.interface import interface
from singletons.signals import progress_signals, window_signals
from singletons.state import app_state
from singletons.undo import undo
from storages.container import Container
from storages.mod_scan import has_vietnamese, may_translate, source_slot_translations
from utils.functions import compare, text_to_stbl
from utils.constants import *


@dataclass(frozen=True)
class ImportStats:
    applied: int = 0
    unchanged: int = 0
    skipped_by_mode: int = 0
    missing: int = 0

    @property
    def total(self) -> int:
        return self.applied + self.unchanged + self.skipped_by_mode + self.missing


def apply_translations(
        items, table, flags=None, replace=True, key=lambda item: item.id, flag=FLAG_VALIDATED) -> ImportStats:
    """Import table[key(item)] into the items as one undo step, marking them with flag.

    flags=None takes items with any flag.
    """
    applied = 0
    unchanged = 0
    skipped_by_mode = 0
    missing = 0

    for i, item in enumerate(items):
        if i % 100 == 0:
            progress_signals.increment.emit()

        if flags is not None and item.flag not in flags:
            skipped_by_mode += 1
            continue

        found = key(item)
        if found not in table:
            missing += 1
            continue

        source = item.source
        dest = item.translate
        translate = table[found]
        if compare(dest, translate) or compare(source, translate):
            unchanged += 1
            continue

        undo.wrap(item)
        applied += 1
        if replace:
            if item.flag != FLAG_UNVALIDATED:
                item.translate_old = item.translate
            item.translate = text_to_stbl(translate)
            item.flag = flag
        else:
            if item.flag == FLAG_UNVALIDATED:
                item.translate = text_to_stbl(translate)
                item.flag = flag
            else:
                item.translate_old = text_to_stbl(translate)

    undo.commit()

    if applied and app_state.tableview:
        app_state.tableview.refresh()

    return ImportStats(
        applied=applied,
        unchanged=unchanged,
        skipped_by_mode=skipped_by_mode,
        missing=missing
    )


def import_paired_translations(pairs: dict, cancelled: bool = False) -> str:
    """Fill the untranslated strings of mods opened from the scan from the packages the scan paired them with.

    pairs maps a mod path to the paths of its translation packages. Returns the message for the user, or ''.
    """
    if cancelled:
        names = sorted({os.path.basename(path) for paths in pairs.values() for path in paths}, key=str.lower)
        return "\n".join([interface.text(
            'ImportDialog', 'Loading was cancelled. Translations were not filled from:')] + names)

    storage = app_state.packages_storage
    destination = config.value('translation', 'destination')
    source = config.value('translation', 'source')
    if source == destination:
        source = 'ENG_US'

    # A mod that did not open was already reported by the load.
    mods = {Container(mod).key: paths for mod, paths in pairs.items() if storage.exists(Container(mod).key)}
    if not mods:
        return ''

    table = {}
    failed = []
    for path in sorted({path for paths in mods.values() for path in paths}, key=str.lower):
        try:
            if not os.path.isfile(path):
                raise OSError(os.strerror(errno.ENOENT))
            strings = storage.read_package(path, by_instance=True)
            # "Save as package writes to the English slot", whatever the source language is. See the scan.
            for locale in (source, 'ENG_US'):
                if not strings:
                    strings = source_slot_translations(
                        path, storage.read_package(path, locale, by_instance=True), destination)
        except Exception as e:  # damaged packages raise more than ValueError; the mods stay open
            failed.append(f'{os.path.basename(path)}: {e}')
            continue
        if not strings:
            failed.append('{}: {}'.format(
                os.path.basename(path), interface.text('Messages', 'Not found text records in this file!')))
        # A paired file can still hold the mod's old English, which the scan counts and the fill must not copy.
        table.update({(path, *key): value for key, value in strings.items() if may_translate(value, destination)})

    def paired_key(item):
        for occurrence in item.occurrences:
            instance = item.resource_for_occurrence(occurrence).base_instance
            for path in mods.get(occurrence.package, ()):
                value = table.get((path, instance, item.id))
                if value is not None and not compare(value, item.source):
                    return path, instance, item.id
        return None

    # Only rows nobody has translated: not the dictionaries, not the mod itself (which may hold Vietnamese in
    # its source slot), not this session.
    items = [item for item in storage.model.items
             if item.flag == FLAG_UNVALIDATED and compare(item.translate, item.source)
             and not (destination == 'VI_VN' and has_vietnamese(item.source))
             and any(occurrence.package in mods for occurrence in item.occurrences)]
    # Nobody has read these yet, and the mod may have changed since they were written: ask for review.
    stats = apply_translations(items, table, key=paired_key, flag=FLAG_PROGRESS)

    message = [interface.text('ImportDialog', 'Filled {} strings from paired translations.').format(stats.applied)]
    if failed:
        message += [interface.text('ImportDialog', 'Not loaded:')] + failed
    return "\n".join(message)


class ImportDialog(QDialog, Ui_ImportDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUi(self)
        self.setWindowIcon(QIcon(':/logo.ico'))

        self.filename = None

        self.btn_import.clicked.connect(self.import_click)
        self.btn_cancel.clicked.connect(self.cancel_click)

        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(interface.text('ImportDialog', 'Import translate'))
        self.header_title.setText(interface.text('ImportDialog', 'Import translate'))
        self.header_detail.setText(interface.text(
            'ImportDialog',
            'Apply matching translations while keeping validated work protected.'
        ))
        self.gb_overwrite.setTitle(interface.text('ImportDialog', 'Overwrite'))
        self.rb_all.setText(interface.text('ImportDialog', 'Everything'))
        self.rb_validated.setText(interface.text('ImportDialog', 'Everything but already validated strings'))
        self.rb_validated_partial.setText(interface.text('ImportDialog',
                                                         'Everything but already validated and partial strings'))
        self.rb_partial.setText(interface.text('ImportDialog', 'Partial strings'))
        self.rb_selection.setText(interface.text('ImportDialog', 'Selection only'))
        self.cb_replace.setText(interface.text('ImportDialog', 'Replace existing translation'))
        self.btn_import.setText(interface.text('ImportDialog', 'Import'))
        self.btn_cancel.setText(interface.text('ImportDialog', 'Cancel'))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.filename = None

    def translate(self) -> ImportStats:
        if not self.filename:
            return ImportStats()

        table = {}

        if self.filename.lower().endswith('.xml'):
            table = app_state.packages_storage.read_xml(self.filename)
        elif self.filename.lower().endswith('.stbl'):
            try:
                table = app_state.packages_storage.read_stbl(self.filename)
            except ValueError as e:
                window_signals.message.emit(str(e))
                return ImportStats()
        elif self.filename.lower().endswith('.package'):
            try:
                table = app_state.packages_storage.read_package(self.filename)
            except ValueError as e:
                window_signals.message.emit(str(e))
                return ImportStats()
        elif self.filename.lower().endswith('.json'):
            table = app_state.packages_storage.read_json(self.filename)
        elif self.filename.lower().endswith('.binary'):
            try:
                table = app_state.packages_storage.read_binary(self.filename)
            except ValueError as e:
                window_signals.message.emit(str(e))
                return ImportStats()

        if self.rb_selection.isChecked():
            items = app_state.tableview.selected_items()
        else:
            items = app_state.packages_storage.items()

        if not table or not items:
            return ImportStats()

        if self.rb_all.isChecked() or self.rb_selection.isChecked():
            flags = None
        elif self.rb_validated.isChecked():
            flags = [FLAG_UNVALIDATED, FLAG_PROGRESS, FLAG_REPLACED]
        elif self.rb_validated_partial.isChecked():
            flags = [FLAG_UNVALIDATED]
        elif self.rb_partial.isChecked():
            flags = [FLAG_PROGRESS, FLAG_REPLACED]
        else:
            flags = []

        progress_signals.initiate.emit(interface.text('System', 'Importing translate...'), len(items) / 100)
        stats = apply_translations(items, table, flags, self.cb_replace.isChecked())
        window_signals.log.emit(interface.text(
            'System',
            'Imported {} translations, unchanged {}, skipped {}, missing {}'
        ).format(stats.applied, stats.unchanged, stats.skipped_by_mode, stats.missing))

        progress_signals.finished.emit()
        return stats

    def import_click(self):
        self.__set_busy(True)
        try:
            self.translate()
        finally:
            self.__set_busy(False)
            self.close()

    def cancel_click(self):
        self.close()

    def __set_busy(self, busy: bool) -> None:
        widgets = (
            self.gb_overwrite,
            self.rb_all,
            self.rb_validated,
            self.rb_validated_partial,
            self.rb_partial,
            self.rb_selection,
            self.cb_replace,
            self.btn_import,
        )
        for widget in widgets:
            widget.setEnabled(not busy)
        self.btn_import.setText(
            interface.text('System', 'Importing translate...')
            if busy else interface.text('ImportDialog', 'Import')
        )
