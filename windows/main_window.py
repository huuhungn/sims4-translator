# -*- coding: utf-8 -*-

import sys
import pyperclip
from functools import partial
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMainWindow, QMenu, QMessageBox
from PySide6.QtGui import QAction, QActionGroup, QIcon

from .ui.main_window import Ui_MainWindow

from .edit_dialog import EditDialog
from .options_dialog import OptionsDialog
from .replace_dialog import ReplaceDialog
from .export_dialog import ExportDialog
from .import_dialog import ImportDialog, import_paired_translations
from .translate_dialog import TranslateDialog
from .release_validation_dialog import ReleaseValidationDialog
from .mod_scan_dialog import ModScanDialog

from singletons.config import config
from singletons.interface import interface
from singletons.signals import progress_signals, window_signals
from singletons.state import app_state
from singletons.undo import undo
from utils.release_validation import (
    PROFILE_SOFT,
    PROFILE_STRICT,
    ValidationRequest,
    validate_release_task,
)
from utils.workspace_warnings import workspace_warnings_report
from utils.functions import open_supported, open_xml, save_package, save_xml
from utils.constants import *
from utils.diagnostics import build_diagnostics_text
from utils.task_runner import TaskRunner


INSPECTOR_STATUS = {
    FLAG_UNVALIDATED: 'Untranslated',
    FLAG_PROGRESS: 'Needs review',
    FLAG_VALIDATED: 'Approved',
    FLAG_TRANSLATED: 'Draft',
    FLAG_REPLACED: 'Edited',
}


class ColumnAction(QAction):

    def __init__(self, parent=None, text=None, index=0) -> None:
        super().__init__(parent)

        self.main_window = parent

        self.setCheckable(True)

        self.__text = text
        self.__index = index

        name = self.config_name
        self.__checked = config.value('view', name) if name else False

        self.setChecked(self.__checked)

        self.triggered.connect(self.clicked)

    def retranslate(self):
        self.setText(interface.text('MainTableView', self.__text))

    @property
    def config_name(self):
        if self.__index == COLUMN_MAIN_ID:
            return 'id'
        elif self.__index == COLUMN_MAIN_INSTANCE:
            return 'instance'
        elif self.__index == COLUMN_MAIN_GROUP:
            return 'group'
        elif self.__index == COLUMN_MAIN_SOURCE:
            return 'source'
        elif self.__index == COLUMN_MAIN_COMMENT:
            return 'comment'
        return None

    def clicked(self):
        self.__checked = not self.__checked
        self.setChecked(self.__checked)
        self.main_window.tableview.setColumnHidden(self.__index, not self.__checked)
        name = self.config_name
        if name:
            config.set_value('view', name, self.__checked)


class MainWindow(QMainWindow, Ui_MainWindow):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUi(self)
        self.__set_window_title()

        self.setAcceptDrops(True)
        self.__workspace_panels_updating = False
        self.__workspace_density_current = None
        self.__filter_density_current = None
        self.__selection_preview_expanded = True
        self.__workspace_summary_text = ''
        self.__workspace_summary_tooltip = ''
        self.__mod_scan_dialog = None
        self.__mod_scan_settings = None
        self.__validation_runner = TaskRunner(max_threads=1, parent=self)
        self.__validation_handle = None
        self.__validation_continue = None
        self.__validation_action = None

        self.tableview.doubleClicked.connect(self.edit_string)
        self.tableview.customContextMenuRequested.connect(self.generate_item_context_menu)

        self.action_load_file.triggered.connect(self.open_hybrid_file)
        self.action_add_file.triggered.connect(self.add_file)
        self.action_scan_mods.triggered.connect(self.scan_mod_folder)
        self.action_save.triggered.connect(self.save)
        self.action_save_as.triggered.connect(self.save_as)
        self.action_finalize.triggered.connect(self.finalize)
        self.action_finalize_as.triggered.connect(self.finalize_as)
        self.action_load_bundle.triggered.connect(self.load_bundle)
        self.action_save_bundle.triggered.connect(self.save_bundle)
        self.action_import_translation.triggered.connect(self.import_translation)
        self.action_export_stbl.triggered.connect(self.export_translation_stbl)
        self.action_export_xml.triggered.connect(self.export_translation_xml)
        self.action_export_xml_dp.triggered.connect(self.export_translation_xml_dp)
        self.action_export_json_s4s.triggered.connect(self.export_translation_json_s4s)
        self.action_export_binary_s4s.triggered.connect(self.export_translation_binary_s4s)
        self.action_export_translation_hub_csv.triggered.connect(self.export_translation_hub_csv)
        self.action_save_dictionary.triggered.connect(self.save_dictionary)
        self.action_close.triggered.connect(self.close_package)
        self.action_exit.triggered.connect(sys.exit)

        self.action_replace.triggered.connect(self.replace)
        self.action_translate_from_dictionaries.triggered.connect(self.translate_from_dict)
        self.action_validate_all_translations.triggered.connect(self.validate_2_all)
        self.action_reset_all_translations.triggered.connect(self.validate_0_all)
        self.action_translate.triggered.connect(self.batch_translate)
        self.action_workspace_warnings.triggered.connect(self.workspace_warnings)
        self.action_validate_release.triggered.connect(self.validate_release)
        self.action_undo.triggered.connect(self.undo_restore)

        self.action_activity_dock.triggered.connect(self.__activity_toggled)
        self.action_activity_dock.setChecked(config.value('view', 'activity_visible') is not False)

        self.action_options.triggered.connect(self.options)
        self.__group_action_group = QActionGroup(self)
        self.__group_action_group.setExclusive(True)
        self.__group_action_group.addAction(self.action_group_original)
        self.__group_action_group.addAction(self.action_group_highbit)
        self.__group_action_group.addAction(self.action_group_lowbit)
        self.action_group_original.triggered.connect(self.group_original)
        self.action_group_highbit.triggered.connect(self.group_highbit)
        self.action_group_lowbit.triggered.connect(self.group_lowbit)

        self.__sync_group_actions()

        self.action_about_qt.triggered.connect(self.about_qt)
        self.action_copy_diagnostics.triggered.connect(self.copy_diagnostics)
        self.action_export_diagnostics.triggered.connect(self.export_diagnostics)
        self.action_about_app = QAction(self)
        self.action_about_app.triggered.connect(self.about_app)
        self.menu_help.insertAction(self.action_about_qt, self.action_about_app)
        self.menu_help.insertSeparator(self.action_about_qt)

        self.action_num_standart.triggered.connect(self.num_standart)
        self.action_num_source.triggered.connect(self.num_source)
        self.action_num_xml_dp.triggered.connect(self.num_xml_dp)

        self.toolbar.search_toggle.triggered.connect(self.search_toggle)
        self.toolbar.filter_validate_0.triggered.connect(self.filter_timer_trigger)
        self.toolbar.filter_validate_1.triggered.connect(self.filter_timer_trigger)
        self.toolbar.filter_validate_2.triggered.connect(self.filter_timer_trigger)
        self.toolbar.filter_validate_3.triggered.connect(self.filter_timer_trigger)
        self.toolbar.filter_validate_4.triggered.connect(self.filter_timer_trigger)
        self.toolbar.edt_search.textChanged.connect(self.search_timer_trigger)
        self.toolbar.cb_files.currentIndexChanged.connect(self.change_file)
        self.toolbar.cb_instances.currentIndexChanged.connect(self.change_instance)
        self.filter_all.clicked.connect(lambda _checked=False: self.clear_status_filters())
        self.filter_original.toggled.connect(
            lambda checked: self.__filter_chip_toggled(self.toolbar.filter_validate_0, checked)
        )
        self.filter_progress.toggled.connect(
            lambda checked: self.__filter_chip_toggled(self.toolbar.filter_validate_1, checked)
        )
        self.filter_validated.toggled.connect(
            lambda checked: self.__filter_chip_toggled(self.toolbar.filter_validate_2, checked)
        )
        self.filter_translated.toggled.connect(
            lambda checked: self.__filter_chip_toggled(self.toolbar.filter_validate_3, checked)
        )
        self.filter_different.toggled.connect(
            lambda checked: self.__filter_chip_toggled(self.toolbar.filter_validate_4, checked)
        )
        self.filter_clear.clicked.connect(lambda _checked=False: self.clear_filters())
        self.__setup_advanced_search_modes()
        self.filter_advanced_toggle.toggled.connect(self.__toggle_advanced_search)
        self.advanced_search_mode.currentIndexChanged.connect(self.__advanced_search_mode_changed)
        self.selection_preview_toggle.clicked.connect(lambda _checked=False: self.toggle_selection_preview())
        self.activity_drawer.expanded_changed.connect(self.__activity_expanded_changed)
        self.activity_drawer.set_expanded(config.value('view', 'activity_expanded') is not False)

        self.__search_flag = SEARCH_IN_ALL
        self.__sync_search_mode_label()
        self.__sync_filter_chips()
        self.__apply_workspace_density(force=True)

        self.edit_dialog = EditDialog()
        self.replace_dialog = ReplaceDialog()
        self.export_dialog = ExportDialog(self)
        self.import_dialog = ImportDialog()
        self.translate_dialog = TranslateDialog()

        self.tableview.set_model()
        self.edit_dialog.tableview.set_model()
        self.__inspector_item = None
        self.tableview.selectionModel().selectionChanged.connect(self.__selection_changed)
        self.inspector_apply.clicked.connect(self.apply_inspector_translation)
        self.inspector_reset.clicked.connect(self.reset_inspector_translation)
        self.inspector_edit.clicked.connect(self.edit_string)
        self.update_inspector_item(None)

        self.num_change()

        self.action_column = [
            ColumnAction(self, 'ID', COLUMN_MAIN_ID),
            ColumnAction(self, 'Instance', COLUMN_MAIN_INSTANCE),
            ColumnAction(self, 'Group', COLUMN_MAIN_GROUP),
            ColumnAction(self, 'Original', COLUMN_MAIN_SOURCE),
            ColumnAction(self, 'Comment', COLUMN_MAIN_COMMENT),
        ]

        for col in self.action_column:
            self.menu_view.insertAction(self.action_insert, col)
        self.menu_view.insertSeparator(self.action_insert)

        self.menu_view.removeAction(self.action_insert)
        self.action_insert = None

        self.filter_timer = QTimer()
        self.filter_timer.setSingleShot(True)
        self.filter_timer.timeout.connect(self.update_proxy)

        progress_signals.initiate.connect(self.__initiate_progress)
        progress_signals.increment.connect(self.__increment_progress)
        progress_signals.finished.connect(self.__finished_progress)

        window_signals.message.connect(self.__message)
        window_signals.log.connect(self.job_drawer.log_message)

        undo.signals.updated.connect(self.__undo_updated)
        undo.signals.restored.connect(self.__undo_restored)

        app_state.packages_storage.signals.loaded.connect(self.__packages_loaded)
        app_state.packages_storage.signals.closed.connect(self.__packages_closed)
        app_state.packages_storage.signals.cleared.connect(self.__packages_cleared)

        self.retranslate()

    def retranslate(self):
        self.action_load_file.setText(interface.text('MainWindow', 'Load file...'))
        self.action_save_as.setText(interface.text('MainWindow', 'Save as...'))
        self.action_close.setText(interface.text('MainWindow', 'Close'))
        self.action_save.setText(interface.text('MainWindow', 'Save'))
        self.action_save_dictionary.setText(interface.text('MainWindow', 'Save dictionary'))
        self.action_replace.setText(interface.text('MainWindow', 'Search and replace...'))
        self.action_validate_all_translations.setText(interface.text('MainWindow', 'Approve all translations'))
        self.action_reset_all_translations.setText(interface.text('MainWindow', 'Reset all translations'))
        self.action_exit.setText(interface.text('MainWindow', 'Exit'))
        self.action_add_file.setText(interface.text('MainWindow', 'Add file...'))
        self.action_scan_mods.setText(interface.text('MainWindow', 'Scan mod folder...'))
        self.action_undo.setText(interface.text('MainWindow', 'Undo'))
        self.action_copy_diagnostics.setText(interface.text('MainWindow', 'Copy diagnostics'))
        self.action_export_diagnostics.setText(interface.text('MainWindow', 'Export diagnostics...'))
        self.action_about_qt.setText(interface.text('MainWindow', 'About Qt...'))
        self.action_about_app.setText(f'About {APP_NAME}...')
        self.action_options.setText(interface.text('MainWindow', 'Options...'))
        self.action_export_xml.setText(interface.text('MainWindow', 'To XML...'))
        self.action_translate_from_dictionaries.setText(interface.text('MainWindow', 'Translate from dictionaries'))
        self.action_translate.setText(interface.text('MainWindow', 'Batch translate...'))
        self.action_workspace_warnings.setText(interface.text('MainWindow', 'Workspace Warnings...'))
        self.action_validate_release.setText(interface.text('MainWindow', 'Validate Release...'))
        self.action_finalize.setText(interface.text('MainWindow', 'Finalize package'))
        self.action_finalize_as.setText(interface.text('MainWindow', 'Finalize package as...'))
        self.action_export_xml_dp.setText(interface.text('MainWindow', 'To XML (Deaderpool\'s STBL editor)...'))
        self.action_export_json_s4s.setText(interface.text('MainWindow', 'To JSON (Sims 4 Studio format)...'))
        self.action_export_binary_s4s.setText(interface.text('MainWindow', 'To Binary (Sims 4 Studio format)...'))
        self.action_export_translation_hub_csv.setText('Sims 4 Translation Hub CSV (*.csv)')
        self.action_group_original.setText(interface.text('MainWindow', 'Original package group (recommended)'))
        self.action_group_original.setToolTip(interface.text(
            'MainWindow',
            'Keep the resource group from the source package. Recommended for normal releases.'
        ))
        self.action_group_highbit.setText(interface.text('MainWindow', 'Force high-bit group (0x8...)'))
        self.action_group_highbit.setToolTip(interface.text(
            'MainWindow',
            'Rewrite displayed and exported STBL resource groups to 0x8... for tools or mods that require high-bit groups.'
        ))
        self.action_export_stbl.setText(interface.text('MainWindow', 'To STBL...'))
        self.action_group_lowbit.setText(interface.text('MainWindow', 'Force low-bit group (0x0...)'))
        self.action_group_lowbit.setToolTip(interface.text(
            'MainWindow',
            'Rewrite displayed and exported STBL resource groups to 0x0... for tools or mods that require low-bit groups.'
        ))
        self.action_import_translation.setText(interface.text('MainWindow', 'Import translation...'))
        self.action_save_bundle.setText(interface.text('MainWindow', 'Save bundle...'))
        self.action_load_bundle.setText(interface.text('MainWindow', 'Load bundle...'))
        self.action_num_standart.setText(interface.text('MainWindow', 'Standart'))
        self.action_num_source.setText(interface.text('MainWindow', 'From the source file'))
        self.action_num_xml.setText(interface.text('MainWindow', 'XML format'))
        self.action_num_xml_dp.setText(interface.text('MainWindow', 'XML format (Deaderpool\'s STBL editor)'))
        self.action_activity_dock.setText(interface.text('MainWindow', 'Activity Dock'))
        self.menu_file.setTitle(interface.text('MainWindow', 'File'))
        self.menu_export_translation.setTitle(interface.text('MainWindow', 'Export translation'))
        self.command_export.setText(interface.text('MainWindow', 'Export'))
        self.command_export.setToolTip(interface.text('MainWindow', 'Export translation'))
        self.menu_translation.setTitle(interface.text('MainWindow', 'Translation'))
        self.menu_view.setTitle(interface.text('MainWindow', 'View'))
        self.menu_numeration.setTitle(interface.text('MainWindow', 'Numeration'))
        self.menu_options.setTitle(interface.text('MainWindow', 'Options'))
        self.menu_group.setTitle(interface.text('MainWindow', 'STBL group'))
        self.menu_group.setToolTip(interface.text('MainWindow', 'STBL group mode'))
        self.__fit_options_menu_width()
        self.menu_help.setTitle(interface.text('MainWindow', 'Help'))
        self.filter_search_label.setText(interface.text('MainWindow', 'Search'))
        self.filter_search.setPlaceholderText(interface.text('MainWindow', 'Search ID, Original, or Translation...'))
        self.filter_search.setToolTip(interface.text(
            'MainWindow',
            'Search ID, original text, and translation text at the same time.'
        ))
        self.filter_advanced_toggle.setText(interface.text('MainWindow', 'Advanced'))
        self.filter_advanced_toggle.setToolTip(interface.text('MainWindow', 'Show advanced search modes'))
        self.advanced_search_mode_label.setText(interface.text('MainWindow', 'Mode'))
        self.filter_status_label.setText(interface.text('MainWindow', 'Status'))
        self.filter_scope_label.setText(interface.text('MainWindow', 'Scope'))
        self.command_scope_label.setText(interface.text('MainWindow', 'Scope'))
        self.filter_file_label.setText(interface.text('MainWindow', 'Package'))
        self.filter_instance_label.setText(interface.text('MainWindow', 'Instance'))
        self.filter_clear.setText(interface.text('MainWindow', 'Clear filters'))
        self.workspace_hint.setText(interface.text('MainWindow', 'Translation table'))
        self.inspector_apply.setText(interface.text('MainWindow', 'Approve'))
        self.inspector_reset.setText(interface.text('MainWindow', 'Reset'))
        self.inspector_edit.setText(interface.text('MainWindow', 'Open Editor'))
        if hasattr(self, 'selection_original_label'):
            self.selection_original_label.setText(interface.text('MainTableView', 'Original'))
        if hasattr(self, 'selection_translation_label'):
            self.selection_translation_label.setText(interface.text('MainTableView', 'Translated'))
        self.selection_original_text.setPlaceholderText(interface.text('MainWindow', 'Select a string to preview full text.'))
        self.selection_translation_text.setPlaceholderText(interface.text('MainWindow', 'Select a string to preview full text.'))
        self.selection_preview_toggle.setText(interface.text(
            'MainWindow',
            'Collapse preview' if self.__selection_preview_expanded else 'Expand preview'
        ))
        self.command_file_label.setText(interface.text('MainWindow', 'File'))
        self.command_export_label.setText(interface.text('MainWindow', 'Export'))
        self.command_translation_label.setText(interface.text('MainWindow', 'Translation'))
        if hasattr(self.job_drawer, 'retranslate'):
            self.job_drawer.retranslate()
        self.__set_command_button_texts()

        for col in self.action_column:
            col.retranslate()

        self.update_workspace_summary()
        self.__setup_advanced_search_modes()
        self.__sync_search_mode_label()
        self.__filter_density_current = None
        self.__update_command_bar_density()
        self.__apply_workspace_density(force=True)

    def __setup_advanced_search_modes(self):
        filled = self.advanced_search_mode.count() > 0
        for i, (label, mode) in enumerate((
                ('Hybrid', SEARCH_IN_ALL),
                ('Contains', SEARCH_CONTAINS),
                ('Exact', SEARCH_EXACT),
                ('Begins with', SEARCH_BEGINS_WITH),
                ('Ends with', SEARCH_ENDS_WITH),
                ('Regex', SEARCH_REGEX),
                ('ID equals', SEARCH_IN_ID),
        )):
            text = interface.text('SearchMode', label)
            if filled:
                self.advanced_search_mode.setItemText(i, text)
            else:
                self.advanced_search_mode.addItem(text, mode)

    def __toggle_advanced_search(self, checked: bool):
        self.advanced_search_panel.setVisible(checked)

    def __advanced_search_mode_changed(self, _index=None):
        self.__search_flag = self.advanced_search_mode.currentData() or SEARCH_IN_ALL
        self.__sync_search_mode_label()
        if self.toolbar.edt_search.text():
            self.filter_timer_trigger()

    def __set_window_title(self):
        title = f'{APP_NAME} {APP_VERSION}'
        if APP_RELEASE_CANDITATE:
            title += ' RC'
        self.setWindowTitle(title)

    def showEvent(self, event):
        app_state.set_tableview(self.tableview)
        app_state.set_monospace(self.monospace)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.__update_command_bar_density()
        self.__apply_workspace_density()
        self.__apply_workspace_summary_text()

    def __workspace_density(self):
        return 'spacious'

    def __update_command_bar_density(self):
        if not hasattr(self, 'command_open'):
            return

        self.__set_command_button_texts()
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        for button in (
                self.command_open,
                self.command_save,
                self.command_import,
                self.command_export,
                self.command_translate,
                self.command_dictionary,
                self.command_validate_release,
        ):
            button.setToolButtonStyle(style)

        self.brand_block.setVisible(False)
        self.brand_subtitle.setVisible(False)
        self.brand_badge.setVisible(False)
        for label in (
                self.command_file_label,
                self.command_export_label,
                self.command_translation_label,
        ):
            label.setVisible(True)

    def __set_command_button_texts(self):
        dictionary_label = interface.text('MainWindow', 'Dictionary')
        dictionary_tooltip = interface.text('MainWindow', 'Save translated strings to dictionary for reuse')
        validate_release_label = interface.text('MainWindow', 'Release QA')
        open_tooltip = (
            self.action_add_file.text()
            if app_state.packages_storage.enabled
            else self.action_load_file.text()
        )
        labels = (
            (self.command_open, interface.text('MainWindow', 'Open'), open_tooltip),
            (self.command_save, interface.text('MainWindow', 'Save'), self.action_save.text()),
            (self.command_import, interface.text('MainWindow', 'Import'), self.action_import_translation.text()),
            (self.command_translate, interface.text('MainWindow', 'Translate'), self.action_translate.text()),
            (self.command_dictionary, dictionary_label, dictionary_tooltip),
            (self.command_validate_release, validate_release_label, self.action_validate_release.text()),
        )
        for button, label, tooltip in labels:
            button.setProperty('commandLabel', label)
            button.setText(label)
            button.setToolTip(tooltip)
            button.setMinimumWidth(max(82, button.fontMetrics().horizontalAdvance(label) + 34))
        self.command_export.setText(interface.text('MainWindow', 'Export'))
        self.command_export.setToolTip(interface.text('MainWindow', 'Export translation'))
        self.command_export.setMinimumWidth(max(94, self.command_export.fontMetrics().horizontalAdvance(self.command_export.text()) + 44))

    def __fit_options_menu_width(self):
        fm = self.menu_options.fontMetrics()
        labels = [
            action.text()
            for action in self.menu_options.actions()
            if not action.isSeparator()
        ]
        if labels:
            longest_label = max(fm.horizontalAdvance(label) for label in labels)
            self.menu_options.setMinimumWidth(max(168, longest_label + 72))

    def __apply_workspace_density(self, force=False):
        if not hasattr(self, 'action_activity_dock'):
            return

        density = self.__workspace_density()
        self.__workspace_density_current = density
        self.__apply_density_layout(density)
        self.__apply_filter_density(density)
        self.__apply_selection_density(density)
        if hasattr(self.activity_drawer, 'set_compact_mode'):
            self.activity_drawer.set_compact_mode(False)

        if force:
            self.__set_workspace_toggle(
                self.action_activity_dock,
                config.value('view', 'activity_visible') is not False
            )

        self.__sync_workspace_panels()

    def __apply_density_layout(self, density):
        self.central_layout.setContentsMargins(8, 8, 8, 8)
        self.central_layout.setSpacing(8)
        self.command_layout.setContentsMargins(14, 10, 14, 10)
        self.command_layout.setSpacing(8)
        self.action_hub_layout.setSpacing(8)
        self.table_panel_layout.setSpacing(7)
        self.workspace_overview_layout.setContentsMargins(12, 9, 12, 9)
        self.workspace_overview_layout.setSpacing(10)
        self.selection_layout.setContentsMargins(12, 8, 12, 8)
        self.selection_layout.setSpacing(7)
        self.selection_header_layout.setSpacing(10)
        preview_height = 78
        self.selection_original_text.setMaximumHeight(preview_height)
        self.selection_translation_text.setMaximumHeight(preview_height)
        self.workspace_hint.setVisible(True)

        for group in (
                self.command_file_group,
                self.command_translation_group,
                self.command_export_group,
        ):
            group.layout().setContentsMargins(8, 5, 8, 5)
        self.command_scope_layout.setContentsMargins(8, 5, 8, 5)

        self.__set_density_property(
            density,
            self.command_bar,
            self.command_scope_group,
            self.workspace_overview,
            self.filter_panel,
            self.selection_bar,
            self.table_panel,
            self.activity_drawer,
        )

    @staticmethod
    def __set_density_property(density, *widgets):
        for widget in widgets:
            widget.setProperty('density', density)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def __apply_filter_density(self, density):
        if self.__filter_density_current == density:
            return

        self.command_scope_group.setVisible(True)
        self.filter_layout.setContentsMargins(12, 7, 12, 7)
        self.filter_layout.setHorizontalSpacing(8)
        self.filter_layout.setVerticalSpacing(5)
        for column in range(8):
            self.filter_layout.setColumnStretch(column, 0)
        self.filter_layout.setColumnStretch(1, 2)
        self.filter_layout.setColumnStretch(2, 2)
        self.filter_layout.setColumnStretch(3, 2)
        self.filter_layout.setColumnStretch(6, 1)
        self.filter_layout.setColumnStretch(7, 1)

        for widget in (
                self.filter_search_label,
                self.filter_status_label,
                self.filter_search,
                self.filter_advanced_toggle,
                self.advanced_search_panel,
                self.filter_all,
                self.filter_original,
                self.filter_translated,
                self.filter_validated,
                self.filter_progress,
                self.filter_file_label,
                self.filter_file,
                self.filter_instance_label,
                self.filter_instance,
                self.filter_different,
                self.filter_clear,
        ):
            widget.setVisible(True)
        self.advanced_search_panel.setVisible(self.filter_advanced_toggle.isChecked())
        self.filter_scope_label.setVisible(False)
        self.filter_file_label.setText(interface.text('MainWindow', 'Package'))
        self.filter_instance_label.setText(interface.text('MainWindow', 'Instance'))
        self.command_scope_label.setVisible(True)
        self.filter_search_mode.setVisible(False)

        self.__filter_density_current = density
        self.__update_filter_counts(app_state.packages_storage.items() if app_state.packages_storage.enabled else ())

    def __apply_selection_density(self, density):
        has_selection = getattr(self, '_MainWindow__inspector_item', None) is not None
        for widget in (
                self.selection_status,
                self.selection_preview_toggle,
                self.selection_validate,
                self.selection_reset,
                self.selection_edit,
        ):
            widget.setVisible(has_selection)
        self.selection_preview.setVisible(has_selection and self.__selection_preview_expanded)
        if has_selection and self.__selection_preview_expanded:
            self.selection_preview.setMinimumHeight(74)
            self.selection_bar.setMinimumHeight(142)
        else:
            self.selection_preview.setMinimumHeight(0)
            self.selection_bar.setMinimumHeight(0)
        self.selection_preview_toggle.setText(interface.text(
            'MainWindow',
            'Collapse preview' if self.__selection_preview_expanded else 'Expand preview'
        ))
        # A low window has no room for table rows below both the preview and the open jobs drawer.
        # The saved drawer setting is kept: the drawer opens again with the room.
        self.activity_drawer.set_expanded(
            config.value('view', 'activity_expanded') is not False and not self.__preview_needs_drawer_room())

    def __preview_needs_drawer_room(self):
        return self.height() < 720 and not self.selection_preview.isHidden()

    def toggle_selection_preview(self):
        self.__selection_preview_expanded = not self.__selection_preview_expanded
        self.__apply_selection_density(self.__workspace_density_current or self.__workspace_density())

    def __set_workspace_toggle(self, button, checked):
        button.blockSignals(True)
        button.setChecked(checked)
        button.blockSignals(False)

    def __activity_toggled(self, checked):
        if self.__workspace_panels_updating:
            return
        config.set_value('view', 'activity_visible', checked)
        config.save()
        self.__sync_workspace_panels()

    def __activity_expanded_changed(self, expanded):
        config.set_value('view', 'activity_expanded', expanded)
        config.save()
        if expanded and self.__preview_needs_drawer_room():
            self.toggle_selection_preview()

    def __sync_workspace_panels(self):
        self.__workspace_panels_updating = True
        activity_visible = self.action_activity_dock.isChecked()
        self.activity_drawer.setVisible(activity_visible)
        self.command_bar.style().unpolish(self.command_bar)
        self.command_bar.style().polish(self.command_bar)
        self.command_bar.update()

        self.__workspace_panels_updating = False

    def dragEnterEvent(self, event):
        event.setAccepted(False)
        filename = event.mimeData().text().lower()
        if filename.endswith('.package') or filename.endswith('.stbl') or filename.endswith('.xml') or filename.endswith('.json') or filename.endswith('.binary'):
            event.setAccepted(True)

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        self.load(event.mimeData().text().replace('file:///', ''))

    def closeEvent(self, event):
        if self.check_modified(True):
            if hasattr(self, 'filter_timer'):
                self.filter_timer.stop()
            config.save()
            event.accept()
        else:
            event.ignore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F1:
            if event.modifiers() and Qt.KeyboardModifier.ControlModifier:
                self.validate_2_all()
            else:
                self.validate_2()

        elif event.key() == Qt.Key.Key_F2:
            self.validate_1()

        elif event.key() == Qt.Key.Key_F4:
            if event.modifiers() and Qt.KeyboardModifier.ControlModifier:
                self.validate_0_all()
            else:
                self.validate_0()

        elif event.key() == Qt.Key.Key_C and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.copy()

        elif event.key() == Qt.Key.Key_V and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.paste()

        elif event.key() in [Qt.Key.Key_Enter, Qt.Key.Key_Return]:
            self.edit_string()

        elif event.key() == Qt.Key.Key_O and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.open_hybrid_file()

        elif event.key() == Qt.Key.Key_S and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.save()

        elif event.key() == Qt.Key.Key_R and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.replace()

        elif event.key() == Qt.Key.Key_Z and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.undo_restore()

        elif event.key() == Qt.Key.Key_T and event.modifiers() and Qt.KeyboardModifier.ControlModifier:
            self.translate()

        else:
            super().keyPressEvent(event)

    def search_toggle(self):
        self.__search_flag = SEARCH_IN_ALL
        if hasattr(self, 'advanced_search_mode'):
            index = self.advanced_search_mode.findData(SEARCH_IN_ALL)
            if index >= 0:
                self.advanced_search_mode.setCurrentIndex(index)
        self.toolbar.search_toggle.setIcon(QIcon(':/images/search_source.png'))
        self.toolbar.search_toggle.setToolTip(interface.text('MainWindow', 'Search ID, original and translation'))
        if self.toolbar.edt_search.text():
            self.filter_timer_trigger()
        self.__sync_search_mode_label()

    def __sync_search_mode_label(self):
        mode = getattr(self, '_MainWindow__search_flag', SEARCH_IN_ALL)
        if hasattr(self, 'advanced_search_mode'):
            current = self.advanced_search_mode.currentData()
            if current is not None:
                mode = current
                self.__search_flag = current

        tooltip = self.__search_tooltip(mode)
        self.filter_search_mode.setText('')
        self.filter_search_mode.setToolTip(tooltip)
        self.filter_search.setToolTip(tooltip)

    @staticmethod
    def __search_tooltip(mode):
        tooltips = {
            SEARCH_IN_ALL: 'Search ID, original text, and translation text at the same time.',
            SEARCH_CONTAINS: 'Search original and translation text that contains the query.',
            SEARCH_EXACT: 'Search original and translation text that exactly matches the query.',
            SEARCH_BEGINS_WITH: 'Search original and translation text that begins with the query.',
            SEARCH_ENDS_WITH: 'Search original and translation text that ends with the query.',
            SEARCH_REGEX: 'Search original, translation, and ID with a regular expression.',
            SEARCH_IN_ID: 'Search exact string ID. Hex values like 0x0000002A are supported.',
        }
        return interface.text('MainWindow', tooltips.get(mode, tooltips[SEARCH_IN_ALL]))

    def update_current_file(self):
        key = None
        if self.toolbar.cb_files.currentIndex() > 0:
            key = self.toolbar.cb_files.currentText()
        elif self.toolbar.cb_files.count() == 2:
            key = self.toolbar.cb_files.itemText(1)
        app_state.set_current_package(key)

    def update_current_instance(self):
        instance = None
        if self.toolbar.cb_instances.currentIndex() > 0:
            instance = self.toolbar.cb_instances.currentText()
        elif self.toolbar.cb_instances.count() == 2:
            instance = self.toolbar.cb_instances.itemText(1)
        app_state.set_current_instance(int(instance, 16) if instance else 0)

    def build_instances_list(self):
        self.toolbar.cb_instances.blockSignals(True)
        self.toolbar.cb_instances.clear()
        self.toolbar.cb_instances.addItem(interface.text('ToolBar', '-- All instances --'))
        if app_state.current_package:
            package = app_state.packages_storage.find(app_state.current_package)
            if package:
                self.toolbar.cb_instances.addItems(package.instances)
        self.toolbar.cb_instances.blockSignals(False)

    def change_file(self):
        self.update_current_file()
        self.build_instances_list()
        self.update_current_instance()
        self.filter_timer_trigger()

    def change_instance(self):
        self.update_current_instance()
        self.filter_timer_trigger()

    def search_timer_trigger(self):
        self.filter_timer.start(250)

    def filter_timer_trigger(self):
        self.filter_timer.start(90)

    def clear_status_filters(self):
        for action in (
                self.toolbar.filter_validate_0,
                self.toolbar.filter_validate_1,
                self.toolbar.filter_validate_2,
                self.toolbar.filter_validate_3,
        ):
            action.setChecked(True)
        self.toolbar.filter_validate_4.setChecked(False)
        self.__sync_filter_chips()
        self.filter_timer_trigger()

    def clear_filters(self):
        self.toolbar.edt_search.clear()
        self.toolbar.cb_files.setCurrentIndex(0)
        self.toolbar.cb_instances.setCurrentIndex(0)
        index = self.advanced_search_mode.findData(SEARCH_IN_ALL)
        if index >= 0:
            self.advanced_search_mode.setCurrentIndex(index)
        self.advanced_search_warning.setText('')
        self.advanced_search_warning.setVisible(False)
        self.clear_status_filters()

    def __filter_chip_toggled(self, action, checked):
        if action.isChecked() != checked:
            action.setChecked(checked)
        self.__sync_filter_chips()
        self.filter_timer_trigger()

    def __sync_filter_chips(self):
        pairs = (
            (self.filter_original, self.toolbar.filter_validate_0),
            (self.filter_progress, self.toolbar.filter_validate_1),
            (self.filter_validated, self.toolbar.filter_validate_2),
            (self.filter_translated, self.toolbar.filter_validate_3),
            (self.filter_different, self.toolbar.filter_validate_4),
        )
        for button, action in pairs:
            button.blockSignals(True)
            button.setChecked(action.isChecked())
            button.blockSignals(False)

        all_statuses = all(action.isChecked() for _, action in pairs[:4]) and not self.toolbar.filter_validate_4.isChecked()
        self.filter_all.blockSignals(True)
        self.filter_all.setChecked(all_statuses)
        self.filter_all.blockSignals(False)

    def update_proxy(self):
        selected_items = self.tableview.selected_items()
        flags = []
        if not self.toolbar.filter_validate_0.isChecked():
            flags.append(FLAG_UNVALIDATED)
        if not self.toolbar.filter_validate_1.isChecked():
            flags.append(FLAG_PROGRESS)
            flags.append(FLAG_REPLACED)
        if not self.toolbar.filter_validate_2.isChecked():
            flags.append(FLAG_VALIDATED)
        if not self.toolbar.filter_validate_3.isChecked():
            flags.append(FLAG_TRANSLATED)

        cb_instances = self.toolbar.cb_instances
        cb_files = self.toolbar.cb_files
        storage = app_state.packages_storage
        storage.proxy.filter(package=cb_files.currentText() if cb_files.currentIndex() > 0 else None,
                             instance=cb_instances.currentText() if cb_instances.currentIndex() > 0 else 0,
                             text=self.toolbar.edt_search.text(),
                             mode=self.__search_flag,
                             flags=flags,
                             different=self.toolbar.filter_validate_4.isChecked())
        self.__sync_advanced_search_warning()
        self.__restore_table_selection(selected_items)
        self.update_workspace_summary()

    def __sync_advanced_search_warning(self):
        error = getattr(app_state.packages_storage.proxy, 'search_error', '')
        self.advanced_search_warning.setText(error)
        self.advanced_search_warning.setVisible(bool(error))

    def __restore_table_selection(self, selected_items):
        if not selected_items:
            return

        model = self.tableview.model()
        selection_model = self.tableview.selectionModel()
        if model is None or selection_model is None:
            return

        source_model = model.sourceModel()
        for item in selected_items:
            try:
                source_row = source_model.filtered.index(item)
            except ValueError:
                continue

            proxy_index = model.mapFromSource(source_model.index(source_row, COLUMN_MAIN_INDEX))
            if proxy_index.isValid():
                self.tableview.selectRow(proxy_index.row())
                return

    def set_state_menu(self):
        state = app_state.packages_storage.enabled

        self.action_import_translation.setEnabled(state)
        self.menu_export_translation.setEnabled(state)
        self.command_export.setEnabled(state)

        self.action_add_file.setEnabled(state)
        self.action_save.setEnabled(state)
        self.action_save_as.setEnabled(state)
        self.action_save_bundle.setEnabled(app_state.packages_storage.multiplied)
        self.action_save_dictionary.setEnabled(state)
        self.action_close.setEnabled(state)
        self.action_replace.setEnabled(state)
        self.action_translate_from_dictionaries.setEnabled(state)
        self.action_validate_all_translations.setEnabled(state)
        self.action_reset_all_translations.setEnabled(state)
        self.action_translate.setEnabled(state)
        self.action_workspace_warnings.setEnabled(state)
        self.action_validate_release.setEnabled(state)

        self.action_finalize.setEnabled(state and not app_state.packages_storage.multiplied)
        self.action_finalize_as.setEnabled(state and not app_state.packages_storage.multiplied)

        self.update_workspace_summary()
        self.__set_command_button_texts()
        if not state:
            self.update_inspector_item(None)

    def check_modified(self, multi: bool = False):
        package = app_state.packages_storage.current_package
        if multi and app_state.packages_storage.modified or not multi and package and package.modified:
            flags = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel

            response = QMessageBox.question(self,
                                            self.windowTitle(),
                                            interface.text('Messages', 'Save dictionary for modified packages?'),
                                            flags,
                                            QMessageBox.StandardButton.NoButton)

            if response == QMessageBox.StandardButton.Yes:
                app_state.dictionaries_storage.save(multi=multi)

            return response != QMessageBox.StandardButton.Cancel

        return True

    @staticmethod
    def load(filename: str, added: bool = False, finished=None):
        if filename:
            def load_package():
                handle = app_state.packages_storage.load(filename, added, asynchronous=True)
                if finished:
                    handle.finished.connect(finished)  # the task starts on the next turn of the event loop

            if not app_state.dictionaries_storage.loaded:
                handle = app_state.dictionaries_storage.load(asynchronous=True)
                handle.result.connect(lambda _result: load_package())
            else:
                load_package()

    def open_file(self, added: bool = False):
        filename = open_supported(True)
        if filename:
            self.load(filename, added)

    def load_file(self):
        self.open_file()

    def open_hybrid_file(self):
        self.open_file(added=app_state.packages_storage.enabled)

    def add_file(self):
        self.open_file(True)

    def scan_mod_folder(self):
        # The dialog keeps its results between openings; texts and counts depend on these settings.
        settings = tuple(config.value(*key) for key in (
            ('interface', 'language'), ('translation', 'source'), ('translation', 'destination')))
        old = self.__mod_scan_dialog
        if old is None or settings != self.__mod_scan_settings:
            if old and old.handle:
                # Its scan still reports to it; deleting it now would raise on the next signal.
                old.handle.finished.connect(lambda _cancelled: old.deleteLater())
            elif old:
                old.deleteLater()
            self.__mod_scan_dialog = ModScanDialog(self)
            self.__mod_scan_settings = settings
        else:
            old.rescan()
        if self.__mod_scan_dialog.exec() == QDialog.DialogCode.Accepted:
            pairs = self.__mod_scan_dialog.selected_pairs
            options = {'finished': partial(self.__fill_paired_translations, pairs)} if pairs else {}
            self.load(self.__mod_scan_dialog.selected_paths, added=app_state.packages_storage.enabled, **options)

    def __fill_paired_translations(self, pairs: dict, cancelled: bool) -> None:
        message = import_paired_translations(pairs, cancelled)
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())
        if message:
            window_signals.message.emit(message)

    def import_translation(self):
        filename = open_supported()
        if filename:
            found = False

            if filename.lower().endswith('.xml'):
                found = app_state.packages_storage.check_xml(filename)
            elif filename.lower().endswith('.stbl'):
                found = app_state.packages_storage.check_stbl(filename)
            elif filename.lower().endswith('.package'):
                try:
                    found = app_state.packages_storage.check_package(filename)
                except ValueError as e:
                    QMessageBox.information(self, self.windowTitle(), str(e))
                    return
            elif filename.lower().endswith('.json'):
                found = app_state.packages_storage.check_json(filename)
            elif filename.lower().endswith('.binary'):
                found = app_state.packages_storage.check_binary(filename)

            if found:
                self.import_dialog.filename = filename
                self.import_dialog.exec()
                self.tableview.refresh()
                self.update_workspace_summary()
                self.update_inspector_item(self.tableview.selected_item())
            else:
                QMessageBox.information(self, self.windowTitle(),
                                        interface.text('Messages', 'Not found text records in this file!'))

    def export_translation_stbl(self):
        self.export_dialog.stbl()

    def export_translation_xml(self):
        self.export_dialog.xml()

    def export_translation_xml_dp(self):
        self.export_dialog.xml_dp()

    def export_translation_json_s4s(self):
        self.export_dialog.json_s4s()

    def export_translation_binary_s4s(self):
        self.export_dialog.binary_s4s()

    def export_translation_hub_csv(self):
        self.export_dialog.translation_hub_csv()

    def translate_from_dict(self):
        for item in app_state.packages_storage.items():
            if item.flag == FLAG_UNVALIDATED:
                translated = app_state.dictionaries_storage.search(source=item.source)
                if translated:
                    undo.wrap(item)
                    item.translate = translated[0]
                    item.flag = FLAG_PROGRESS if len(translated) > 1 else FLAG_TRANSLATED

        self.tableview.refresh()
        self.update_workspace_summary()

        undo.commit()

    def batch_translate(self):
        self.translate_dialog.exec()
        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())

    def translate(self):
        self.translate_dialog.translate_selection()

    @staticmethod
    def save_dictionary():
        app_state.dictionaries_storage.save(force=True)

    def validate_release(self):
        profile_name, accepted = QInputDialog.getItem(
            self,
            interface.text('MainWindow', 'Validate Release'),
            interface.text('MainWindow', 'Validation preset:'),
            (PROFILE_SOFT.name, PROFILE_STRICT.name),
            0,
            False,
        )
        if not accepted:
            return

        items = tuple(app_state.packages_storage.model.items)
        self.__start_release_validation(
            items,
            mode='Manual validation',
            include_untranslated=True,
            conflict_free=config.value('save', 'experemental'),
            profile=profile_name,
            action=self.action_validate_release,
        )

    def workspace_warnings(self):
        report = workspace_warnings_report(
            app_state.packages_storage.model.items,
            config.value('translation', 'destination'),
        )
        window_signals.log.emit(report.summary())
        ReleaseValidationDialog.confirm(self, report, self.__open_validation_issue)

    def __start_release_validation(
            self,
            items,
            mode: str,
            include_untranslated: bool = True,
            conflict_free: bool = False,
            profile=PROFILE_SOFT,
            on_continue=None,
            action=None,
    ):
        if self.__validation_handle:
            self.__validation_handle.cancel()

        request = ValidationRequest(
            tuple(items or ()),
            mode=mode,
            destination_locale=config.value('translation', 'destination'),
            include_untranslated=include_untranslated,
            conflict_free=conflict_free,
            profile=profile,
        )
        self.__validation_continue = on_continue
        self.__validation_action = action
        if action:
            action.setEnabled(False)

        self.__validation_handle = self.__validation_runner.start(
            validate_release_task,
            request,
            job_name=f'{interface.text("MainWindow", "Validating release")}: {interface.text("MainWindow", mode)}'
        )
        self.__validation_handle.result.connect(
            lambda report, handle=self.__validation_handle: self.__validation_result(report, handle)
        )
        self.__validation_handle.error.connect(
            lambda error, handle=self.__validation_handle: self.__validation_error(error, handle)
        )
        self.__validation_handle.finished.connect(
            lambda cancelled, handle=self.__validation_handle: self.__validation_finished(cancelled, handle)
        )
        return self.__validation_handle

    def __validation_result(self, report, handle):
        if self.__validation_handle is not handle:
            return

        window_signals.log.emit(report.summary())
        should_continue = ReleaseValidationDialog.confirm(self, report, self.__open_validation_issue)
        continuation = self.__validation_continue
        self.__validation_continue = None
        if should_continue and continuation:
            continuation()

    def __validation_error(self, error, handle):
        if self.__validation_handle is not handle:
            return
        message = getattr(error, 'message', str(error))
        window_signals.log.emit(message)
        window_signals.message.emit(message)
        self.__validation_continue = None

    def __validation_finished(self, cancelled: bool, handle):
        if self.__validation_handle is not handle:
            return
        if cancelled:
            window_signals.log.emit(interface.text('MainWindow', 'Validation cancelled'))
            self.__validation_continue = None
        self.__validation_handle = None
        if self.__validation_action:
            self.set_state_menu()
            self.__validation_action = None

    def __open_validation_issue(self, item):
        if not item:
            return
        self.edit_dialog.prepare(item)
        self.edit_dialog.exec()
        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(item)

    def save(self):
        package = app_state.packages_storage.current_package
        if package:
            self.__start_release_validation(
                app_state.packages_storage.primary_items(package.key),
                mode='Save as package',
                include_untranslated=True,
                conflict_free=config.value('save', 'experemental'),
                on_continue=package.save,
                action=self.action_save,
            )
        else:
            self.save_as()

    def save_as(self):
        package = app_state.packages_storage.current_package
        filename = save_package(
            package.filename if package else 'translate_merged_' + config.value('translation',
                                                                                'destination'))
        if filename:
            self.__start_release_validation(
                app_state.packages_storage.model.items,
                mode='Save as package',
                include_untranslated=True,
                conflict_free=config.value('save', 'experemental'),
                on_continue=lambda filename=filename: app_state.packages_storage.save(filename),
                action=self.action_save_as,
            )

    def finalize(self):
        package = app_state.packages_storage.current_package
        if package:
            self.__start_release_validation(
                app_state.packages_storage.primary_items(package.key),
                mode='Finalize package',
                include_untranslated=True,
                conflict_free=False,
                on_continue=package.finalize,
                action=self.action_finalize,
            )

    def finalize_as(self):
        package = app_state.packages_storage.current_package
        if package:
            filename = save_package(package.name)
            if filename:
                self.__start_release_validation(
                    app_state.packages_storage.primary_items(package.key),
                    mode='Finalize package',
                    include_untranslated=True,
                    conflict_free=False,
                    on_continue=lambda filename=filename: package.finalize(filename),
                    action=self.action_finalize_as,
                )

    @staticmethod
    def load_bundle():
        filename = open_xml()
        if filename:
            def load_packages():
                app_state.packages_storage.load_bundle(filename, asynchronous=True)

            if not app_state.dictionaries_storage.loaded:
                handle = app_state.dictionaries_storage.load(asynchronous=True)
                handle.result.connect(lambda _result: load_packages())
            else:
                load_packages()

    @staticmethod
    def save_bundle():
        filename = save_xml('packages_bundle')
        if filename:
            app_state.packages_storage.save_bundle(filename)

    def edit_string(self):
        item = self.tableview.selected_item()
        if item:
            self.edit_dialog.prepare(item)
            self.edit_dialog.exec()
            self.tableview.refresh()
            self.update_workspace_summary()
            self.update_inspector_item(item)

    def validate_selected(self, flag):
        if not app_state.packages_storage.enabled:
            return

        items = self.tableview.selected_items()
        for item in items:
            undo.wrap(item)
            item.flag = flag
            item.translate_old = None
            if flag == FLAG_UNVALIDATED:
                item.translate = item.source

        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())

        undo.commit()

    def validate_all(self, flag):
        if not app_state.packages_storage.enabled:
            return

        for item in app_state.packages_storage.items():
            undo.wrap(item)
            item.flag = flag
            item.translate_old = None
            if flag == FLAG_UNVALIDATED:
                item.translate = item.source

        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())

        undo.commit()

    def validate_0(self):
        self.validate_selected(FLAG_UNVALIDATED)

    def validate_0_all(self):
        self.validate_all(FLAG_UNVALIDATED)

    def validate_1(self):
        self.validate_selected(FLAG_PROGRESS)

    def validate_2(self):
        self.validate_selected(FLAG_VALIDATED)

    def validate_2_all(self):
        self.validate_all(FLAG_VALIDATED)

    def copy(self):
        item = self.tableview.selected_item()
        if item:
            pyperclip.copy(item.translate)

    def paste(self):
        if not app_state.packages_storage.enabled:
            return

        paste = pyperclip.paste()
        for item in self.tableview.selected_items():
            undo.wrap(item)
            item.translate = paste
            item.translate_old = None
            item.flag = FLAG_VALIDATED

        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())

        undo.commit()

    def close_package(self):
        package = app_state.current_package
        if self.check_modified(package is None):
            app_state.packages_storage.close()

    def replace(self):
        if app_state.packages_storage.enabled:
            self.replace_dialog.exec()
            self.tableview.refresh()
            self.update_workspace_summary()
            self.update_inspector_item(self.tableview.selected_item())

    def options(self):
        dlg = OptionsDialog(self)
        dlg.exec()
        dlg.deleteLater()
        self.edit_dialog.refresh_api_list()
        self.translate_dialog.refresh_api_list()

    def copy_diagnostics(self):
        QApplication.clipboard().setText(build_diagnostics_text())
        window_signals.message.emit(interface.text('MainWindow', 'Diagnostics copied to clipboard.'))

    def export_diagnostics(self):
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            interface.text('MainWindow', 'Export diagnostics...'),
            str(Path.home() / 'sims4-translator-diagnostics.txt'),
            interface.text('MainWindow', 'Diagnostics text (*.txt)'),
        )
        if not path:
            return

        Path(path).write_text(build_diagnostics_text(), encoding='utf-8')
        window_signals.message.emit(interface.text('MainWindow', 'Diagnostics exported.'))

    @Slot()
    def __selection_changed(self):
        self.update_inspector_item(self.tableview.selected_item())

    def update_workspace_summary(self):
        storage = app_state.packages_storage
        if not storage or not storage.enabled:
            self.__set_workspace_summary(interface.text('MainWindow', 'No package loaded'), '')
            self.workspace_hint.setText(interface.text('MainWindow', 'Workspace stats'))
            self.__update_filter_counts(())
            return

        items = list(storage.items())
        total = len(items)
        visible = len(storage.model.filtered)
        validated = sum(1 for item in items if item.flag == FLAG_VALIDATED)
        translated = sum(1 for item in items if item.flag == FLAG_TRANSLATED)
        progress = sum(1 for item in items if item.flag in (FLAG_PROGRESS, FLAG_REPLACED))
        original = sum(1 for item in items if item.flag == FLAG_UNVALIDATED)
        package_count = len(getattr(storage, 'packages', []))

        summary_parts, tooltip_parts = self.__workspace_stats_parts(
            visible,
            total,
            package_count,
            validated,
            translated,
            progress,
            original,
        )

        self.__set_workspace_summary(' · '.join(summary_parts), '\n'.join(tooltip_parts))
        self.workspace_hint.setText(interface.text('MainWindow', 'Workspace stats'))
        self.__update_filter_counts(items)

    def __set_workspace_summary(self, text: str, tooltip: str):
        self.__workspace_summary_text = text
        self.__workspace_summary_tooltip = tooltip
        self.workspace_summary.setToolTip(tooltip)
        self.__apply_workspace_summary_text()

    def __apply_workspace_summary_text(self):
        if not hasattr(self, 'workspace_summary'):
            return
        text = self.__workspace_summary_text or self.workspace_summary.text()
        available = self.workspace_summary.width()
        if available <= 0 or not self.workspace_summary.isVisible():
            self.workspace_summary.setText(text)
            self.workspace_summary.setToolTip(self.__workspace_summary_tooltip)
            return
        available = max(available - 6, 80)
        elided = self.workspace_summary.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, available)
        self.workspace_summary.setText(elided)
        self.workspace_summary.setToolTip(self.__workspace_summary_tooltip)

    def __workspace_stats_parts(
            self,
            visible: int,
            total: int,
            package_count: int,
            approved: int,
            draft: int,
            review: int,
            untranslated: int,
    ):
        summary_parts = [
            f'{self.__format_filter_count(visible, compact=True)}/{self.__format_filter_count(total, compact=True)} '
            f'{interface.text("MainWindow", "shown")}',
            self.__format_package_count(package_count),
            f'{self.__format_filter_count(approved, compact=True)} {interface.text("MainWindow", "approved")}',
        ]
        tooltip_parts = [
            f'{visible:,}/{total:,} {interface.text("MainWindow", "shown")}',
            self.__format_package_count(package_count, compact=False),
            f'{approved:,} {interface.text("MainWindow", "approved")}',
        ]

        if draft:
            summary_parts.append(f'{self.__format_filter_count(draft, compact=True)} {interface.text("MainWindow", "draft")}')
            tooltip_parts.append(f'{draft:,} {interface.text("MainWindow", "draft")}')

        summary_parts.extend((
            f'{self.__format_filter_count(review, compact=True)} {interface.text("MainWindow", "needs review")}',
            f'{self.__format_filter_count(untranslated, compact=True)} {interface.text("MainWindow", "untranslated")}',
        ))
        tooltip_parts.extend((
            f'{review:,} {interface.text("MainWindow", "needs review")}',
            f'{untranslated:,} {interface.text("MainWindow", "untranslated")}',
        ))
        return summary_parts, tooltip_parts

    def __update_filter_counts(self, items):
        items = tuple(items)
        counts = {
            'all': len(items),
            'original': sum(1 for item in items if item.flag == FLAG_UNVALIDATED),
            'translated': sum(1 for item in items if item.flag == FLAG_TRANSLATED),
            'validated': sum(1 for item in items if item.flag == FLAG_VALIDATED),
            'progress': sum(1 for item in items if item.flag in (FLAG_PROGRESS, FLAG_REPLACED)),
            'different': sum(1 for item in items if item.source_old or item.translate_old),
        }
        labels = (
            (self.filter_all, 'All', counts['all']),
            (self.filter_original, 'Untranslated', counts['original']),
            (self.filter_translated, 'Draft', counts['translated']),
            (self.filter_validated, 'Approved', counts['validated']),
            (self.filter_progress, 'Needs review', counts['progress']),
            (self.filter_different, 'Modified only', counts['different']),
        )
        for button, label, value in labels:
            translated_label = interface.text('MainWindow', label)
            button.setText(f'{translated_label} {self.__format_filter_count(value, compact=True)}')
            button.setToolTip(f'{translated_label}: {value:,}')
        self.filter_translated.setVisible(False)

    @staticmethod
    def __format_filter_count(value, compact=False):
        if compact and value >= 1000:
            return f'{value / 1000:.1f}k'
        if value >= 100000:
            return f'{value / 1000:.1f}k'
        if value >= 10000:
            return f'{value // 1000}k'
        return f'{value:,}'

    @staticmethod
    def __format_package_count(value, compact=True):
        count = str(value) if compact else f'{value:,}'
        noun = interface.text('MainWindow', 'package' if value == 1 else 'packages')
        return f'{count} {noun}'

    def update_inspector_item(self, item):
        self.__inspector_item = item
        enabled = item is not None

        self.selection_bar.setProperty('active', enabled)
        self.inspector_apply.setEnabled(enabled)
        self.inspector_reset.setEnabled(enabled)
        self.inspector_edit.setEnabled(enabled)

        if not enabled:
            self.inspector_meta.setText(interface.text('MainWindow', 'No string selected'))
            self.inspector_status.setText(interface.text('MainWindow', 'Idle'))
            self.inspector_status.setProperty('state', 'idle')
            self.selection_original_text.clear()
            self.selection_translation_text.clear()
            self.__apply_selection_density(self.__workspace_density_current or self.__workspace_density())
            self.__refresh_inspector_status_style()
            return

        self.inspector_meta.setText(
            f'{interface.text("MainWindow", "Selected string")}: {item.id_hex} | {item.instance_hex}'
        )
        self.inspector_status.setText(interface.text('Status', INSPECTOR_STATUS.get(item.flag, 'Unknown')))
        self.inspector_status.setProperty('state', str(item.flag))
        self.selection_original_text.setPlainText(item.source)
        self.selection_translation_text.setPlainText(item.translate)
        self.__apply_selection_density(self.__workspace_density_current or self.__workspace_density())
        self.__refresh_inspector_status_style()

    def apply_inspector_translation(self):
        item = self.__inspector_item
        if item is None:
            return

        wrapped = self.__wrap_for_undo(item)
        item.translate_old = None
        item.flag = FLAG_VALIDATED
        if wrapped:
            undo.commit()
        self.__sync_after_inspector_change(item)

    def reset_inspector_translation(self):
        item = self.__inspector_item
        if item is None:
            return

        wrapped = self.__wrap_for_undo(item)
        item.translate = item.source
        item.translate_old = None
        item.flag = FLAG_UNVALIDATED
        if wrapped:
            undo.commit()
        self.__sync_after_inspector_change(item)

    def __sync_after_inspector_change(self, item):
        if app_state.packages_storage.enabled and hasattr(app_state.dictionaries_storage, 'update'):
            app_state.dictionaries_storage.update(item)
        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(item)

    @staticmethod
    def __wrap_for_undo(item):
        storage = app_state.packages_storage
        package = storage.find(item.package) if storage and item.package else None
        if package:
            undo.wrap(item)
            return True
        return False

    def __refresh_inspector_status_style(self):
        self.inspector_status.style().unpolish(self.inspector_status)
        self.inspector_status.style().polish(self.inspector_status)
        self.inspector_status.update()
        self.selection_bar.style().unpolish(self.selection_bar)
        self.selection_bar.style().polish(self.selection_bar)
        self.selection_bar.update()

    def group_change(self):
        self.__sync_group_actions()

        storage = app_state.packages_storage
        if not storage or not storage.enabled:
            return

        use_original = bool(config.value('group', 'original'))
        use_highbit = bool(config.value('group', 'highbit'))
        for item in storage.model.items:
            rid = item[RECORD_MAIN_RESOURCE_ORIGINAL]
            if not use_original:
                rid = item[RECORD_MAIN_RESOURCE_ORIGINAL].convert_group(highbit=use_highbit)
            item[RECORD_MAIN_GROUP] = rid.group
            item[RECORD_MAIN_RESOURCE] = rid

        self.tableview.refresh()
        self.update_workspace_summary()
        self.update_inspector_item(self.tableview.selected_item())

    def group_original(self):
        config.set_value('group', 'original', True)
        config.set_value('group', 'highbit', False)
        config.set_value('group', 'lowbit', False)
        config.save()
        self.group_change()

    def group_highbit(self):
        config.set_value('group', 'original', False)
        config.set_value('group', 'highbit', True)
        config.set_value('group', 'lowbit', False)
        config.save()
        self.group_change()

    def group_lowbit(self):
        config.set_value('group', 'original', False)
        config.set_value('group', 'highbit', False)
        config.set_value('group', 'lowbit', True)
        config.save()
        self.group_change()

    def __sync_group_actions(self):
        use_original = bool(config.value('group', 'original'))
        use_highbit = bool(config.value('group', 'highbit'))
        use_lowbit = bool(config.value('group', 'lowbit'))
        if not (use_original or use_highbit or use_lowbit):
            use_original = True

        self.action_group_original.setChecked(use_original)
        self.action_group_highbit.setChecked(not use_original and use_highbit)
        self.action_group_lowbit.setChecked(not use_original and not use_highbit)

    def num_change(self):
        numeration = config.value('view', 'numeration')
        self.action_num_standart.setChecked(numeration == NUMERATION_STANDART)
        self.action_num_source.setChecked(numeration == NUMERATION_SOURCE)
        self.action_num_xml_dp.setChecked(numeration == NUMERATION_XML_DP)
        self.tableview.refresh()

    def num_standart(self):
        config.set_value('view', 'numeration', NUMERATION_STANDART)
        self.num_change()

    def num_source(self):
        config.set_value('view', 'numeration', NUMERATION_SOURCE)
        self.num_change()

    def num_xml(self):
        config.set_value('view', 'numeration', NUMERATION_XML)
        self.num_change()

    def num_xml_dp(self):
        config.set_value('view', 'numeration', NUMERATION_XML_DP)
        self.num_change()

    @staticmethod
    def undo_restore():
        undo.restore()

    @staticmethod
    def about_qt():
        QApplication.instance().aboutQt()

    def about_app(self):
        text = (
            f'<h2>{APP_NAME}</h2>'
            f'<p>Version {APP_VERSION}</p>'
            '<p>A community-maintained fork focused on faster package workflows, '
            'dedupe-safe exports, and a clearer translation workspace.</p>'
            f'<p>Fork: <a href="{APP_FORK_URL}">{APP_FORK_URL}</a><br>'
            f'Upstream: <a href="{APP_UPSTREAM_URL}">{APP_UPSTREAM_URL}</a></p>'
            f'<p>License: {APP_LICENSE}</p>'
            f'<p><small>{APP_DISCLAIMER}</small></p>'
        )
        QMessageBox.about(self, f'About {APP_NAME}', text)

    def generate_item_context_menu(self, position):
        index = self.sender().indexAt(position)
        if not index.isValid():
            return

        position.setY(position.y() + 22)

        context_menu = QMenu()

        edit_action = context_menu.addAction(QIcon(':/images/edit.png'), interface.text('MainWindow', 'Edit String'))
        edit_action.setShortcut('Enter')

        context_menu.addSeparator()

        validate_2_action = context_menu.addAction(QIcon(':/images/validate_2.png'), interface.text('MainWindow', 'Approve'))
        validate_2_action.setShortcut('F1')

        validate_1_action = context_menu.addAction(QIcon(':/images/validate_1.png'), interface.text('MainWindow', 'Mark as needs review'))
        validate_1_action.setShortcut('F2')

        validate_0_action = context_menu.addAction(QIcon(':/images/validate_0.png'),
                                                   interface.text('MainWindow', 'Cancel translation'))
        validate_0_action.setShortcut('F4')

        context_menu.addSeparator()

        copy_action = context_menu.addAction(QIcon(':/images/copy.png'), interface.text('MainWindow', 'Copy'))
        copy_action.setShortcut('Ctrl+C')

        paste_action = context_menu.addAction(QIcon(':/images/paste.png'), interface.text('MainWindow', 'Paste'))
        paste_action.setShortcut('Ctrl+V')

        context_menu.addSeparator()

        translate_action = context_menu.addAction(QIcon(':/images/api.png'), interface.text('MainWindow', 'Translate'))
        translate_action.setShortcut('Ctrl+T')

        action = context_menu.exec_(self.sender().mapToGlobal(position))
        if action is None:
            return

        if action == edit_action:
            self.edit_string()

        if action == copy_action:
            self.copy()

        if action == paste_action:
            self.paste()

        if action == translate_action:
            self.translate()

        if action == validate_2_action:
            self.validate_2()

        if action == validate_1_action:
            self.validate_1()

        if action == validate_0_action:
            self.validate_0()

    @Slot(str)
    def __message(self, text: str):
        self.job_drawer.log_message(text)
        QMessageBox.information(self, self.windowTitle(), text)

    @Slot(str, int)
    def __initiate_progress(self, message: str, value: int):
        self.job_drawer.start_legacy(message, value)

    @Slot()
    def __increment_progress(self):
        self.job_drawer.increment_legacy()

    @Slot()
    def __finished_progress(self):
        self.job_drawer.finish_legacy()

    @Slot()
    def __undo_updated(self):
        self.action_undo.setEnabled(undo.available)

    @Slot()
    def __undo_restored(self):
        self.action_undo.setEnabled(undo.available)
        self.tableview.refresh()
        self.update_workspace_summary()

    @Slot(list)
    def __packages_loaded(self, keys: list):
        self.toolbar.cb_files.blockSignals(True)
        self.toolbar.cb_files.addItems(keys)
        if len(keys) == 1:
            self.toolbar.cb_files.setCurrentIndex(self.toolbar.cb_files.count() - 1)
        self.toolbar.cb_files.blockSignals(False)

        self.update_current_file()
        self.build_instances_list()
        self.update_current_instance()

        self.filter_timer.start()

        self.set_state_menu()

    @Slot(str)
    def __packages_closed(self, key: str):
        self.toolbar.cb_files.blockSignals(True)
        self.toolbar.cb_files.removeItem(self.toolbar.cb_files.findText(key))
        self.toolbar.cb_files.setCurrentIndex(0)
        self.toolbar.cb_files.blockSignals(False)

        self.update_current_file()
        self.build_instances_list()
        self.update_current_instance()

        self.filter_timer.start()

        self.set_state_menu()

    @Slot()
    def __packages_cleared(self):
        self.toolbar.cb_files.blockSignals(True)
        self.toolbar.cb_files.clear()
        self.toolbar.cb_files.addItem(interface.text('ToolBar', '-- All files --'))
        self.toolbar.cb_files.setCurrentIndex(0)
        self.toolbar.cb_files.blockSignals(False)

        self.toolbar.cb_instances.blockSignals(True)
        self.toolbar.cb_instances.clear()
        self.toolbar.cb_instances.addItem(interface.text('ToolBar', '-- All instances --'))
        self.toolbar.cb_instances.setCurrentIndex(0)
        self.toolbar.cb_instances.blockSignals(False)

        self.update_current_file()
        self.update_current_instance()

        self.filter_timer.start()

        self.set_state_menu()
