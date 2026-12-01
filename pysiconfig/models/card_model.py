# -*- coding: utf-8 -*-
"""Modèle de table pour les poinçons d'une puce SI."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

ORANGE = "#b9770e"
GREY = "#666666"


class CardPunchTableModel(QAbstractTableModel):
    """Expose une liste de :class:`~.card.CardPunch` à un QTableView."""

    HEADERS = ("N°", "Code", "Heure", "Date")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._punches = []

    # -- API Qt ---------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._punches)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if (orientation == Qt.Orientation.Horizontal
                and 0 <= section < len(self.HEADERS)):
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._punches):
            return None

        punch = self._punches[index.row()]
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return str(index.row() + 1)
            if column == 1:
                return punch.control_text()
            if column == 2:
                return punch.time_text()
            if column == 3:
                return punch.date_text()
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            return punch.tooltip()

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (0, 1, 2):
                return (Qt.AlignmentFlag.AlignHCenter
                        | Qt.AlignmentFlag.AlignVCenter)
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ForegroundRole:
            if column == 1 and punch.control is not None and punch.control >= 512:
                return QBrush(QColor(ORANGE))
            if column == 2 and punch.time is None:
                return QBrush(QColor(GREY))
        return None

    # -- API applicative ------------------------------------------------------
    def set_punches(self, punches):
        self.beginResetModel()
        self._punches = list(punches)
        self.endResetModel()

    def clear(self):
        self.set_punches([])

    def punches(self):
        return list(self._punches)
