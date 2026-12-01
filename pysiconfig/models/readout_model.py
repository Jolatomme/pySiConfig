# -*- coding: utf-8 -*-
"""Modèle de table pour les fiches de lecture de la mémoire station."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

from .memory_model import SORT_ROLE

GREY = "#666666"
ORANGE = "#b9770e"
RED = "#b03a2e"


def _time_seconds(value):
    if value is None:
        return float("-inf")
    return value.seconds + (43_200 if value.pm else 0)


class ReadoutTableModel(QAbstractTableModel):
    """Expose des :class:`~.readout_backup.ReadoutBackupRecord` à une vue."""

    HEADERS = (
        "Adresse", "Puce", "Génération", "Identité", "Poinçons",
        "Départ", "Arrivée", "Pile", "Remarques",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._records = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._records)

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
        if not index.isValid() or not 0 <= index.row() < len(self._records):
            return None

        record = self._records[index.row()]
        card = record.card
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return "0x%06X" % record.address
            if column == 1:
                return str(card.number) if card is not None else ""
            if column == 2:
                return record.generation.label if record.generation else "inconnue"
            if column == 3:
                if card is None:
                    return ""
                return "oui" if record.holder_present else "non"
            if column == 4:
                return str(record.punch_count) if card is not None else ""
            if column == 5:
                return card.start.display() if card is not None and card.start else ""
            if column == 6:
                return (card.finish.display()
                        if card is not None and card.finish else "")
            if column == 7:
                if card is None or card.siac is None:
                    return ""
                voltage = card.siac.battery_voltage
                if voltage is None:
                    return ""
                return ("%.2f V" % voltage).replace(".", ",")
            if column == 8:
                return record.problem_text()
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            parts = [record.label()]
            if card is not None and card.siac is not None:
                if card.siac.battery_voltage is not None:
                    parts.append(("pile : %.2f V" % card.siac.battery_voltage)
                                 .replace(".", ","))
                if card.siac.low_battery is True:
                    parts.append("pile faible")
            problems = record.problem_text()
            if problems:
                parts.append(problems)
            return " · ".join(parts)

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (0, 1, 3, 4, 7):
                return (Qt.AlignmentFlag.AlignHCenter
                        | Qt.AlignmentFlag.AlignVCenter)
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ForegroundRole:
            if column == 8 and record.problem_text():
                return QBrush(QColor(RED))
            if column == 0:
                return QBrush(QColor(GREY))

        if role == SORT_ROLE:
            if column == 0:
                return record.address
            if column == 1:
                return int(record.number or 0)
            if column == 2:
                return record.generation.label if record.generation else ""
            if column == 3:
                return 1 if record.holder_present else 0
            if column == 4:
                return record.punch_count
            if column == 5:
                return _time_seconds(card.start if card is not None else None)
            if column == 6:
                return _time_seconds(card.finish if card is not None else None)
            if column == 7:
                if card is None or card.siac is None:
                    return float("-inf")
                return card.siac.battery_voltage or float("-inf")
            return record.problem_text()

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


class ReadoutPunchTableModel(QAbstractTableModel):
    """Expose les poinçons d'une fiche avec un affichage lisible.

    Contrairement au tableau de la puce lue en direct, ce modèle ne montre
    ni les octets bruts ni les noms du porteur.
    """

    HEADERS = ("N°", "Poste", "Heure", "Date tCard")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._punches = []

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
                return punch.time.clock_text() if punch.time else "—"
            if column == 3:
                return punch.date_text()
            return None

        if role == Qt.ItemDataRole.ToolTipRole:
            parts = []
            if punch.control is not None:
                parts.append("numéro de poste : %d" % punch.control)
            else:
                parts.append("numéro de poste absent")
            parts.append(punch.time.tooltip() if punch.time
                         else "heure absente")
            if punch.date is not None:
                parts.append(punch.date.tooltip())
            return " · ".join(parts)

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (0, 1, 2):
                return (Qt.AlignmentFlag.AlignHCenter
                        | Qt.AlignmentFlag.AlignVCenter)
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ForegroundRole:
            if column == 1 and punch.control is None:
                return QBrush(QColor(GREY))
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
