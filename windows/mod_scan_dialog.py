# -*- coding: utf-8 -*-

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from singletons.config import config
from singletons.interface import interface
from storages.mod_scan import (
    STATUS_COMPLETE,
    STATUS_NO_TEXT,
    STATUS_PARTIAL,
    STATUS_UNREADABLE,
    STATUS_UNTRANSLATED,
    STATUSES,
    ModScanRequest,
    scan_mod_folder_task,
)
from themes import balanced as theme
from utils.task_runner import TaskRunner
from widgets.comboboxes import NoWheelComboBox

COLUMN_PACKAGE, COLUMN_STRINGS, COLUMN_TRANSLATED, COLUMN_STATUS = range(4)

STATUS_COLORS = {
    STATUS_UNTRANSLATED: theme.TEXT,
    STATUS_PARTIAL: theme.WARNING,
    STATUS_COMPLETE: theme.SUCCESS,
    STATUS_NO_TEXT: theme.TEXT_MUTED,
    STATUS_UNREADABLE: theme.TEXT_ERROR,
}

# One runner for the app's lifetime. A dialog must not own one: destroying a QThreadPool waits for
# its worker while holding the GIL that the worker needs to finish, and both threads hang.
_scan_runner = TaskRunner(max_threads=1)


def default_mods_folder() -> str:
    folder = config.value('temporary', 'mods_directory') or os.path.join(
        os.path.expanduser('~'), 'Documents', 'Electronic Arts', 'The Sims 4', 'Mods')
    return os.path.normpath(str(folder)) if os.path.isdir(str(folder)) else ''


def status_name(status: str) -> str:
    return {
        STATUS_UNTRANSLATED: interface.text('ModScanDialog', 'Untranslated'),
        STATUS_PARTIAL: interface.text('ModScanDialog', 'Partial'),
        STATUS_COMPLETE: interface.text('ModScanDialog', 'Complete'),
        STATUS_NO_TEXT: interface.text('ModScanDialog', 'No text'),
        STATUS_UNREADABLE: interface.text('ModScanDialog', 'Unreadable'),
    }[status]


class ModScanModel(QAbstractTableModel):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = ()

    def set_rows(self, rows) -> None:
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return (
                interface.text('ModScanDialog', 'Package'),
                interface.text('ModScanDialog', 'Strings'),
                interface.text('ModScanDialog', 'Translated'),
                interface.text('ModScanDialog', 'Status'),
            )[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None

        row = self.rows[index.row()]
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == COLUMN_PACKAGE:
                return row.name
            if column == COLUMN_STATUS:
                if row.translation_file:
                    return interface.text('ModScanDialog', 'No text (translation file)')
                return status_name(row.status)
            if row.status == STATUS_UNREADABLE:
                return '-'
            return f'{row.strings if column == COLUMN_STRINGS else row.translated:,}'
        if role == Qt.ItemDataRole.UserRole:  # sort key
            return (row.name.lower(), row.strings, row.translated, STATUSES.index(row.status))[column]
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [row.path]
            if row.error:
                lines.append(row.error)
            if row.translations:
                lines.append(interface.text('ModScanDialog', 'Translations found in: {}').format(
                    ', '.join(row.translations)))
            return '\n'.join(lines)
        if role == Qt.ItemDataRole.ForegroundRole and column == COLUMN_STATUS:
            return QBrush(QColor(STATUS_COLORS[row.status]))
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (COLUMN_STRINGS, COLUMN_TRANSLATED):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class ModScanProxy(QSortFilterProxyModel):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.query = ''
        self.status = ''
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_filters(self, query: str, status: str) -> None:
        self.beginFilterChange()
        self.query = query.strip().lower()
        self.status = status or ''
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, source_row: int, source_parent) -> bool:
        row = self.sourceModel().rows[source_row]
        return (not self.status or row.status == self.status) and self.query in row.name.lower()


class ModScanDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected_paths = []
        self.selected_pairs = {}  # mod path -> paths of the translation packages its row names
        self.folder = ''
        self.handle = None
        self.__has_rows = False  # a finished scan is on screen
        self.__source = config.value('translation', 'source')
        self.__destination = config.value('translation', 'destination')

        self.setWindowTitle(interface.text('ModScanDialog', 'Scan Mod Folder'))
        self.setWindowIcon(QIcon(':/logo.ico'))
        self.setMinimumSize(760, 480)
        self.resize(980, 640)
        self.setModal(True)

        self.model = ModScanModel(self)
        self.proxy = ModScanProxy(self)
        self.proxy.setSourceModel(self.model)
        self.__setup_ui()

        self.set_folder(default_mods_folder())
        self.__show_message(
            interface.text('ModScanDialog', 'No folder scanned yet'),
            interface.text('ModScanDialog', 'Choose your Mods folder to see which packages still need translation.'),
        )

    def __setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header = QFrame(self)
        header.setObjectName('dialogHeader')
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.setSpacing(6)
        title = QLabel(interface.text('ModScanDialog', 'Scan Mod Folder'), header)
        title.setObjectName('dialogTitle')
        hint = QLabel(interface.text(
            'ModScanDialog',
            'See how much of each package is translated into {}. Nothing in the folder is changed.',
        ).format(self.__destination), header)
        hint.setObjectName('dialogHint')
        hint.setWordWrap(True)

        self.folder_edit = QLineEdit(header)
        self.folder_edit.setReadOnly(True)
        folder_label = QLabel(interface.text('ModScanDialog', 'Folder'), header)
        folder_label.setBuddy(self.folder_edit)
        self.btn_choose = QPushButton(interface.text('ModScanDialog', 'Choose folder...'), header)
        self.btn_choose.setObjectName('secondaryButton')
        self.btn_choose.clicked.connect(self.choose_folder)
        self.btn_scan = QPushButton(interface.text('ModScanDialog', 'Scan'), header)
        self.btn_scan.setObjectName('secondaryButton')
        self.btn_scan.clicked.connect(self.scan)

        folder_row = QHBoxLayout()
        folder_row.addWidget(folder_label)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.btn_choose)
        folder_row.addWidget(self.btn_scan)
        header_layout.addWidget(title)
        header_layout.addWidget(hint)
        header_layout.addLayout(folder_row)
        layout.addWidget(header)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText(interface.text('ModScanDialog', 'Search packages...'))
        self.search.setAccessibleName(interface.text('ModScanDialog', 'Search packages...'))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self.__apply_filters())
        status_label = QLabel(interface.text('ModScanDialog', 'Status'), self)
        self.status_filter = NoWheelComboBox(self)
        self.status_filter.addItem(interface.text('ModScanDialog', 'All statuses'), '')
        for status in STATUSES:
            self.status_filter.addItem(status_name(status), status)
        self.status_filter.currentIndexChanged.connect(lambda _index: self.__apply_filters())
        status_label.setBuddy(self.status_filter)

        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        filters.addWidget(status_label)
        filters.addWidget(self.status_filter)
        layout.addLayout(filters)

        self.table = QTableView(self)
        self.table.setAccessibleName(interface.text('ModScanDialog', 'Scan Mod Folder'))
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)  # Tab must leave the table
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COLUMN_PACKAGE, Qt.SortOrder.AscendingOrder)
        columns = self.table.horizontalHeader()
        columns.setSectionResizeMode(COLUMN_PACKAGE, QHeaderView.ResizeMode.Stretch)
        for column, width in ((COLUMN_STRINGS, 90), (COLUMN_TRANSLATED, 110), (COLUMN_STATUS, 220)):
            columns.resizeSection(column, width)
        self.table.doubleClicked.connect(lambda _index: self.open_selected())
        self.table.selectionModel().selectionChanged.connect(lambda *_args: self.__update_open_button())

        message = QFrame(self)
        message.setObjectName('emptyState')
        message_layout = QVBoxLayout(message)
        message_layout.setContentsMargins(24, 24, 24, 24)
        self.message_title = QLabel(message)
        self.message_title.setObjectName('emptyTitle')
        self.message_hint = QLabel(message)
        self.message_hint.setObjectName('dialogHint')
        message_layout.addStretch(1)
        for label in (self.message_title, self.message_hint):
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setTextFormat(Qt.TextFormat.PlainText)
            message_layout.addWidget(label)
        message_layout.addStretch(1)

        self.pages = QStackedWidget(self)
        self.pages.addWidget(message)
        self.pages.addWidget(self.table)
        layout.addWidget(self.pages, 1)

        self.progress_row = QWidget(self)
        progress_layout = QHBoxLayout(self.progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        self.progress_label = QLabel(self.progress_row)
        self.progress_label.setObjectName('dialogHint')
        self.progress_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_label.setMinimumWidth(1)  # long file names must not widen the dialog
        self.progress_bar = QProgressBar(self.progress_row)
        self.progress_bar.setFixedWidth(220)
        self.btn_cancel = QPushButton(interface.text('ModScanDialog', 'Cancel'), self.progress_row)
        self.btn_cancel.setObjectName('secondaryButton')
        self.btn_cancel.clicked.connect(self.cancel_scan)
        progress_layout.addWidget(self.progress_label, 1)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.btn_cancel)
        self.progress_row.setVisible(False)
        layout.addWidget(self.progress_row)

        self.count_label = QLabel(self)
        self.count_label.setObjectName('dialogHint')
        self.btn_open = QPushButton(interface.text('ModScanDialog', 'Open selected'), self)
        self.btn_open.setObjectName('primaryButton')
        self.btn_open.setEnabled(False)
        self.btn_open.setDefault(True)
        self.btn_open.clicked.connect(self.open_selected)
        btn_close = QPushButton(interface.text('ModScanDialog', 'Close'), self)
        btn_close.setObjectName('secondaryButton')
        btn_close.clicked.connect(self.reject)

        footer = QHBoxLayout()
        footer.addWidget(self.count_label, 1)
        footer.addWidget(self.btn_open)
        footer.addWidget(btn_close)
        layout.addLayout(footer)

    def rescan(self) -> None:
        """Refresh a finished scan: packages may have been saved since."""
        if self.__has_rows:
            self.scan()

    def set_folder(self, folder: str) -> None:
        self.folder = folder
        self.folder_edit.setText(folder)
        self.btn_scan.setEnabled(bool(folder))

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, interface.text('ModScanDialog', 'Choose folder...'), self.folder)
        if folder:
            folder = os.path.normpath(folder)
            config.set_value('temporary', 'mods_directory', folder)
            self.set_folder(folder)
            self.scan()

    def scan(self) -> None:
        if not self.folder:
            return
        self.cancel_scan()
        self.__has_rows = False
        self.model.set_rows(())
        self.count_label.clear()
        self.__show_message(interface.text('ModScanDialog', 'Scanning packages...'))
        self.__set_scanning(True)

        handle = _scan_runner.start(
            scan_mod_folder_task,
            ModScanRequest(self.folder, self.__source, self.__destination),
            job_name=interface.text('ModScanDialog', 'Scan Mod Folder'),
        )
        self.handle = handle
        handle.progress.connect(lambda progress, h=handle: self.__progress(h, progress))
        handle.result.connect(lambda rows, h=handle: self.__scanned(h, rows))
        handle.error.connect(lambda error, h=handle: self.__failed(h, error))
        handle.finished.connect(lambda cancelled, h=handle: self.__finished(h, cancelled))

    def cancel_scan(self) -> None:
        if self.handle:
            self.handle.cancel()

    def open_selected(self) -> None:
        indexes = self.table.selectionModel().selectedRows()
        rows = [self.model.rows[self.proxy.mapToSource(index).row()] for index in sorted(
            indexes, key=lambda index: index.row())]
        rows = [row for row in rows if not os.path.isdir(row.path)]  # rows for unreadable folders
        if rows:
            self.selected_paths = [row.path for row in rows]
            self.selected_pairs = {row.path: tuple(os.path.join(self.folder, name) for name in row.translations)
                                   for row in rows if row.translations}
            self.accept()

    def done(self, result: int) -> None:
        self.cancel_scan()
        super().done(result)

    def __set_scanning(self, scanning: bool) -> None:
        self.progress_row.setVisible(scanning)
        self.btn_choose.setEnabled(not scanning)
        self.btn_scan.setEnabled(not scanning and bool(self.folder))
        if scanning:
            self.progress_bar.setRange(0, 0)
            self.progress_label.clear()
            self.btn_cancel.setFocus()

    def __progress(self, handle, progress) -> None:
        if handle is not self.handle or handle.cancelled:
            return
        self.progress_bar.setRange(0, progress.total)
        self.progress_bar.setValue(progress.current)
        self.progress_label.setText(progress.message)

    def __scanned(self, handle, rows) -> None:
        if handle is not self.handle or handle.cancelled:
            return
        self.model.set_rows(rows)
        self.__has_rows = True
        self.__apply_filters()
        self.search.setFocus()

    def __failed(self, handle, error) -> None:
        if handle is self.handle:
            self.__show_message(interface.text('ModScanDialog', 'The folder could not be scanned'), error.message)

    def __finished(self, handle, cancelled: bool) -> None:
        if handle is not self.handle:
            return
        self.handle = None
        self.__set_scanning(False)
        if cancelled or handle.cancelled:  # a late cancel drops the result too
            self.__show_message(
                interface.text('ModScanDialog', 'Scan cancelled'),
                interface.text('ModScanDialog', 'Press Scan to start again.'),
            )
            self.btn_scan.setFocus()

    def __apply_filters(self) -> None:
        self.table.clearSelection()
        self.proxy.set_filters(self.search.text(), self.status_filter.currentData())
        if not self.__has_rows:
            return
        total = self.model.rowCount()
        shown = self.proxy.rowCount()
        if shown:
            self.pages.setCurrentWidget(self.table)
        elif total:
            self.__show_message(
                interface.text('ModScanDialog', 'No matches'),
                interface.text('ModScanDialog', 'No packages match the search and status filter.'),
            )
        else:
            self.__show_message(
                interface.text('ModScanDialog', 'No packages found'),
                interface.text('ModScanDialog', 'This folder and its subfolders contain no .package files.'),
            )
        self.count_label.setText(
            interface.text('ModScanDialog', 'Showing {} of {} packages').format(shown, total))
        self.__update_open_button()

    def __show_message(self, title: str, hint: str = '') -> None:
        self.message_title.setText(title)
        self.message_hint.setText(hint)
        self.pages.setCurrentIndex(0)
        self.__update_open_button()

    def __update_open_button(self) -> None:
        self.btn_open.setEnabled(
            self.pages.currentWidget() is self.table and self.table.selectionModel().hasSelection())
