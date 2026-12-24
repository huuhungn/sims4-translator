# -*- coding: utf-8 -*-

import html

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QTextDocument
from PySide6.QtWidgets import (
    QProxyStyle,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionHeader,
    QStyleOptionViewItem,
    QToolTip,
)

import themes.balanced as theme

from singletons.config import config
from singletons.interface import interface
from singletons.state import app_state
from utils.constants import *
from widgets.token_highlight import (
    TOKEN_BRACE,
    TOKEN_LINEBREAK,
    TOKEN_NUMBER,
    TOKEN_SIM,
    TOKEN_TAG,
    iter_highlight_tokens,
)


STATUS_META = {
    FLAG_UNVALIDATED: ('Untranslated', theme.UNVALIDATED_BAR),
    FLAG_PROGRESS: ('Needs review', theme.WARNING),
    FLAG_VALIDATED: ('Approved', theme.SUCCESS),
    FLAG_TRANSLATED: ('Draft', theme.BORDER_FOCUS),
    FLAG_REPLACED: ('Edited', theme.EDITOR_FEMALE),
}


TABLE_ROW_HEIGHTS = {
    'compact': 38,
    'comfortable': 44,
}


class GridPalette:

    def __init__(self) -> None:
        colors = theme
        self.surface = QColor(colors.SURFACE)
        self.panel = QColor(colors.PANEL)
        self.panel_alt = QColor(colors.PANEL_ALT)
        self.panel_raised = QColor(colors.PANEL_RAISED)
        self.border = QColor(colors.BORDER)
        self.accent = QColor(colors.ACCENT)
        self.muted = QColor(colors.TEXT_MUTED)
        self.text = QColor(colors.TEXT)
        self.disabled = QColor(colors.TEXT_DISABLED)
        self.selection = QColor(colors.SELECTION)
        self.selection_text = QColor(colors.SELECTION_TEXT)
        self.warning = QColor(colors.WARNING)
        self.different = QColor(colors.DIFFERENT_TABLEVIEW)
        self.token_brace = QColor(colors.ACCENT)
        self.token_linebreak = QColor(colors.TEXT_ERROR)
        self.token_number = QColor(colors.WARNING)
        self.token_sim = QColor(colors.EDITOR_SIMNAME)
        self.token_tag = QColor(colors.BORDER_FOCUS)

    def row_background(self, row: int, selected: bool = False) -> QColor:
        if selected:
            return self.selection
        return self.panel if row % 2 == 0 else self.panel_alt


class MainDelegatePaint(QStyledItemDelegate):

    def __init__(self, parent=None, row_density: str = None):
        super().__init__(parent)

        self.model = app_state.packages_storage.model
        self.proxy = app_state.packages_storage.proxy
        self.palette = GridPalette()
        self.row_density = self.__normalize_row_density(
            row_density or config.value('view', 'row_density') or 'comfortable'
        )

    @property
    def row_height(self) -> int:
        return TABLE_ROW_HEIGHTS[self.row_density]

    def paint(self, painter, option, index):
        item = self.__item(index)
        if item is None:
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing, True)

        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        self.__paint_background(painter, opt, index, item, selected)

        if index.column() == COLUMN_MAIN_FLAG:
            self.__paint_status(painter, opt, item)
        elif index.column() in (COLUMN_MAIN_SOURCE, COLUMN_MAIN_TRANSLATE):
            self.__paint_rich_text(painter, opt, index, selected)
        else:
            self.__paint_text(painter, opt, index, selected)

        if opt.state & QStyle.StateFlag.State_HasFocus:
            focus_rect = opt.rect.adjusted(1, 1, -2, -2)
            painter.setPen(self.palette.accent)
            painter.drawRoundedRect(focus_rect, 4, 4)

        painter.restore()

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), self.row_height)

    def helpEvent(self, event, view, option, index):
        if index.column() not in (COLUMN_MAIN_SOURCE, COLUMN_MAIN_TRANSLATE):
            return super().helpEvent(event, view, option, index)

        text = index.data(Qt.ItemDataRole.DisplayRole) or ''
        if not text:
            QToolTip.hideText()
            return True

        QToolTip.showText(
            event.globalPos(),
            self.__tooltip_html(str(text)),
            view,
            option.rect,
            12000,
        )
        return True

    @staticmethod
    def __normalize_row_density(row_density: str) -> str:
        return row_density if row_density in TABLE_ROW_HEIGHTS else 'comfortable'

    def __item(self, index):
        try:
            row = self.proxy.mapToSource(index).row()
            if 0 <= row < len(self.model.filtered):
                return self.model.filtered[row]
        except (AttributeError, IndexError):
            return None
        return None

    def __paint_background(self, painter, option, index, item, selected: bool) -> None:
        color = self.palette.row_background(index.row(), selected)

        if not selected and (
                index.column() == COLUMN_MAIN_SOURCE and item.source_old or
                index.column() == COLUMN_MAIN_TRANSLATE and item.translate_old
        ):
            color = self.__mix(color, self.palette.warning, 0.18)

        painter.fillRect(option.rect, color)

        painter.setPen(self.palette.border)
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

    def __paint_status(self, painter, option, item) -> None:
        label, color = STATUS_META.get(item.flag, ('Unknown', self.palette.muted.name()))

        pill_rect = option.rect.adjusted(8, 10, -8, -10)
        if pill_rect.width() < 28:
            pill_rect = option.rect.adjusted(4, 12, -4, -12)

        fill = QColor(color)
        fill.setAlpha(62)
        border = QColor(color)

        painter.setPen(border)
        painter.setBrush(fill)
        painter.drawRoundedRect(pill_rect, pill_rect.height() / 2, pill_rect.height() / 2)

        painter.setPen(border)
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, interface.text('Status', label))

    def __paint_rich_text(self, painter, option, index, selected: bool) -> None:
        text = index.data(Qt.ItemDataRole.DisplayRole) or ''
        rect = option.rect.adjusted(10, 5, -10, -5)

        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(option.font)
        document.setTextWidth(rect.width())
        document.setHtml(self.__highlight_html(text, selected))

        painter.save()
        painter.translate(rect.topLeft())
        painter.setClipRect(QRectF(0, 0, rect.width(), rect.height()))
        document.drawContents(painter, QRectF(0, 0, rect.width(), rect.height()))
        painter.restore()

    def __paint_text(self, painter, option, index, selected: bool) -> None:
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if text is None:
            return

        text = str(text)
        rect = option.rect.adjusted(10, 0, -10, 0)
        color = self.palette.selection_text if selected else self.palette.text

        if text in ('[NULL]', '[SPACEBAR]'):
            color = self.palette.disabled

        painter.setPen(color)
        alignment = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        if index.column() in (COLUMN_MAIN_INDEX, COLUMN_MAIN_ID, COLUMN_MAIN_INSTANCE,
                              COLUMN_MAIN_GROUP):
            alignment = Qt.AlignmentFlag.AlignCenter

        elided = option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect, alignment, elided)

    def __highlight_html(self, text: str, selected: bool) -> str:
        text_color, contents = self.__highlight_fragment(text, selected)
        return (
            '<body style="margin:0; padding:0;">'
            f'<span style="color: {text_color.name()}; line-height: 1.25;">'
            f'{contents}'
            '</span>'
            '</body>'
        )

    def __tooltip_html(self, text: str) -> str:
        text_color, contents = self.__highlight_fragment(text, selected=False)
        return (
            '<div style="'
            'width: 680px;'
            'margin: 0;'
            'padding: 2px;'
            'white-space: normal;'
            f'color: {text_color.name()};'
            'line-height: 1.3;'
            '">'
            f'{contents}'
            '</div>'
        )

    def __highlight_fragment(self, text: str, selected: bool) -> tuple[QColor, str]:
        text_color = self.palette.selection_text if selected else self.palette.text

        parts = []
        pos = 0
        for token_match in iter_highlight_tokens(text):
            parts.append(html.escape(text[pos:token_match.start]))
            token = html.escape(token_match.text)
            token_color, token_bg = self.__token_style(token_match.kind, selected)
            parts.append(
                '<span style="'
                f'color: {token_color.name()};'
                f'background-color: {token_bg.name()};'
                'font-weight: 600;'
                'white-space: nowrap;'
                '">'
                f'{token}'
                '</span>'
            )
            pos = token_match.end
        parts.append(html.escape(text[pos:]))

        return text_color, ''.join(parts)

    def __token_style(self, kind: str, selected: bool) -> tuple[QColor, QColor]:
        color_map = {
            TOKEN_BRACE: self.palette.token_brace,
            TOKEN_LINEBREAK: self.palette.token_linebreak,
            TOKEN_NUMBER: self.palette.token_number,
            TOKEN_SIM: self.palette.token_sim,
            TOKEN_TAG: self.palette.token_tag,
        }
        token_color = self.palette.selection_text if selected else color_map.get(kind, self.palette.token_brace)
        token_bg = self.__mix(color_map.get(kind, self.palette.token_brace), self.palette.panel_raised, 0.74)
        return token_color, token_bg

    @staticmethod
    def __mix(a: QColor, b: QColor, ratio: float) -> QColor:
        ratio = max(0.0, min(1.0, ratio))
        inverse = 1.0 - ratio
        return QColor(
            int(a.red() * inverse + b.red() * ratio),
            int(a.green() * inverse + b.green() * ratio),
            int(a.blue() * inverse + b.blue() * ratio),
        )


class DictionaryDelegatePaint(QStyledItemDelegate):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.palette = GridPalette()

    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.fillRect(option.rect, self.palette.row_background(index.row(), selected))
        super().paint(painter, option, index)


class HeaderProxy(QProxyStyle):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.text_color = QColor(theme.TEXT)

    def drawControl(self, element, option, painter, widget=None):
        if element == QStyle.ControlElement.CE_HeaderLabel:
            sort_option = option.sortIndicator
            rect = option.rect

            text_width = option.fontMetrics.horizontalAdvance(option.text)
            text_height = option.fontMetrics.height()
            text_rect = QRect(rect.left() + (rect.width() - text_width) / 2,
                              rect.top() + 1 + (rect.height() - text_height) / 2,
                              text_width, text_height)
            painter.setPen(self.text_color)
            painter.drawText(text_rect, option.text)

            sort_icon = None
            if sort_option == QStyleOptionHeader.SortIndicator.SortDown:
                sort_icon = ':/images/life/arrow_down.png'
            elif sort_option == QStyleOptionHeader.SortIndicator.SortUp:
                sort_icon = ':/images/life/arrow_up.png'

            if sort_icon:
                # The glyph fills only the middle half of the image, so a smaller box leaves a speck.
                sort_rect = QRect(rect.left() + (rect.width() - 12) // 2, rect.top(), 12, 12)
                painter.drawPixmap(sort_rect, QIcon(sort_icon).pixmap(12, 12))

        else:
            super().drawControl(element, option, painter, widget)
