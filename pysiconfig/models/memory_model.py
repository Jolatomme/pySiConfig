# -*- coding: utf-8 -*-
"""Modèle de table pour les poinçons lus dans la mémoire de la station."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1


class MemoryTableModel(QAbstractTableModel):
    """Expose une liste de dicts {'card', 'time', 'error'} à un QTableView."""

    HEADERS = ("Puce", "Date", "Heure", "Erreur")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._records = []

    # -- API Qt ---------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._records)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self.HEADERS):
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._records):
            return None

        record = self._records[index.row()]
        when = record.get("time")
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return str(record.get("card", ""))
            if column == 1:
                return when.strftime("%d/%m/%Y") if when else ""
            if column == 2:
                if when is None:
                    return ""
                return when.strftime("%H:%M:%S.") + "%03d" % (when.microsecond // 1000)
            if column == 3:
                return record.get("error", "")
            return None

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (0, 3):
                return Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == SORT_ROLE:
            if column == 0:
                return int(record.get("card") or 0)
            if column == 1:
                return when.timestamp() if when else float("-inf")
            if column == 2:
                if when is None:
                    return float("-inf")
                return (when.hour * 3600 + when.minute * 60 + when.second
                        + when.microsecond / 1_000_000)
            return record.get("error", "")

        if (role == Qt.ItemDataRole.ForegroundRole and column == 3
                and record.get("error")):
            return QBrush(QColor("#b03a2e"))

        return None

    # -- API applicative ------------------------------------------------------
    def set_records(self, records):
        self.beginResetModel()
        self._records = list(records)
        self.endResetModel()

    def clear(self):
        self.set_records([])

    def records(self):
        return list(self._records)
