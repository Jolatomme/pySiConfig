# -*- coding: utf-8 -*-
"""Fenêtre principale de l'interface SPORTident (couche vue).

La vue ne dialogue jamais avec le port série : elle émet des signaux vers le
contrôleur et expose des méthodes pour afficher l'état fourni par le modèle.
"""

from __future__ import annotations

import datetime
from pathlib import Path

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..models.card_model import CardPunchTableModel
from ..models.memory_model import SORT_ROLE, MemoryTableModel
from ..models.readout_model import ReadoutPunchTableModel, ReadoutTableModel
from ..models.station import (
    MODELS,
    MODES,
    default_readout_record_filename,
    is_readout_mode,
)

MODE_DISPLAY = {
    0x01: "Réglages spéciaux SIAC (Air+)",
    0x02: "Poste de contrôle (Control)",
    0x03: "Départ (Start)",
    0x04: "Arrivée (Finish)",
    0x05: "Lecture (Readout)",
    0x06: "Vidange ancienne version (Clear)",
    0x07: "Vidange (Clear)",
    0x0A: "Vérification (Check)",
    0x0B: "Imprimante (Printout)",
    0x0C: "Départ à déclencheur (Sprinter)",
    0x0D: "Arrivée à déclencheur (Sprinter)",
    0x12: "Poste balise Air+ (Beacon Control)",
    0x13: "Départ balise Air+ (Beacon Start)",
    0x14: "Arrivée balise Air+ (Beacon Finish)",
    0x15: "Lecture balise Air+ (Beacon Readout)",
}

GREEN = "#1e8449"
ORANGE = "#b9770e"
RED = "#b03a2e"
GREY = "#666666"


def _fmt_int(value):
    return f"{int(value):,}".replace(",", " ")


def _format_blocks(blocks):
    """Retourne un vidage hexadécimal lisible des blocs d'une puce."""
    lines = []
    for number in sorted(blocks):
        data = bytes(blocks[number])
        lines.append("Bloc %d (%d octets)" % (number, len(data)))
        lines.append("-" * 72)
        for offset in range(0, len(data), 16):
            chunk = data[offset:offset + 16]
            hexa = " ".join("%02X" % octet for octet in chunk)
            ascii_part = "".join(
                chr(octet) if 32 <= octet < 127 else "." for octet in chunk)
            lines.append("%04X  %-47s  %s" % (offset, hexa, ascii_part))
        lines.append("")
    return "\n".join(lines)


class MainWindow(QMainWindow):
    """Fenêtre unique de l'application : connexion, configuration, mémoire."""

    connectRequested = Signal(str)
    disconnectRequested = Signal()
    refreshRequested = Signal()
    portsRefreshRequested = Signal()
    applyRequested = Signal(int, int)
    timeSyncRequested = Signal()
    baudChangeRequested = Signal(int)
    beepRequested = Signal()
    memoryReadRequested = Signal()
    memoryExportRequested = Signal()
    memoryExportDetailRequested = Signal()
    readoutRecordExportRequested = Signal(object, int, str)
    memoryEraseRequested = Signal()
    cardReadRequested = Signal()
    cardCancelRequested = Signal()
    debugToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("pySiConfig — Station SPORTident BSM7 / BSM8")
        self.resize(1080, 720)
        self.setMinimumSize(900, 620)

        self._connected = False
        self._busy = False
        self._card_waiting = False
        self._card = None
        self._port = ""
        self._baud = None
        self._config = {}
        self._station_time = None
        self._config_read_at = None

        self._memory_model = MemoryTableModel(self)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(self._memory_model)
        self._proxy.setSortRole(SORT_ROLE)
        self._proxy.setDynamicSortFilter(True)

        self._readout_model = ReadoutTableModel(self)
        self._readout_proxy = QSortFilterProxyModel(self)
        self._readout_proxy.setSourceModel(self._readout_model)
        self._readout_proxy.setSortRole(SORT_ROLE)
        self._readout_proxy.setDynamicSortFilter(True)

        self._card_model = CardPunchTableModel(self)

        self._build_ui()
        self._connect_view_signals()

        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._update_clock)
        self._clock.start()

        self._update_clock()
        self.set_connection_state(False)

    # ------------------------------------------------------------------ UI --
    def _build_ui(self):
        central = QWidget(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 8)
        root.setSpacing(10)
        root.addWidget(self._build_connection_bar())

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_configuration_tab(), "Configuration")
        self.tabs.addTab(self._build_memory_tab(), "Mémoire")
        self.tabs.addTab(self._build_card_tab(), "Puce SI")
        self.tabs.addTab(self._build_log_tab(), "Journal")
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self._status_label = QLabel("Prêt.")
        self.statusBar().addWidget(self._status_label, 1)
        self._progress = QProgressBar(self)
        self._progress.setRange(0, 0)
        self._progress.setFixedWidth(150)
        self._progress.setTextVisible(False)
        self._progress.hide()
        self.statusBar().addPermanentWidget(self._progress)

    def _build_connection_bar(self):
        box = QGroupBox("Connexion", self)
        layout = QHBoxLayout(box)
        layout.setSpacing(8)

        layout.addWidget(QLabel("Port série :", box))
        self.port_combo = QComboBox(box)
        self.port_combo.setEditable(True)
        self.port_combo.setMinimumWidth(300)
        self.port_combo.lineEdit().setPlaceholderText("/dev/ttyUSB0, COM4…")
        layout.addWidget(self.port_combo, 1)

        self.refresh_ports_btn = QPushButton("Rafraîchir", box)
        self.refresh_ports_btn.setToolTip("Relancer la détection des ports série")
        layout.addWidget(self.refresh_ports_btn)

        self.connect_btn = QPushButton("Connecter", box)
        self.connect_btn.setToolTip("Ouvrir le dialogue avec la station (38400 puis 4800 bauds)")
        layout.addWidget(self.connect_btn)

        self.disconnect_btn = QPushButton("Déconnecter", box)
        layout.addWidget(self.disconnect_btn)

        self.refresh_btn = QPushButton("Actualiser l'état", box)
        self.refresh_btn.setToolTip("Relire la configuration de la station")
        layout.addWidget(self.refresh_btn)

        self.connection_status = QLabel("● Déconnecté", box)
        self.connection_status.setMinimumWidth(120)
        layout.addWidget(self.connection_status)

        return box

    def _build_configuration_tab(self):
        tab = QWidget(self)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(10)
        right = QVBoxLayout()
        right.setSpacing(10)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        outer.addLayout(columns)
        outer.addStretch(1)
        footer = QLabel(
            "Le mode, le code et l'heure sont conservés par la station après "
            "extinction : elle peut ensuite être utilisée seule sur le terrain.",
            tab)
        footer.setWordWrap(True)
        footer.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        outer.addWidget(footer)

        # -- informations station ------------------------------------------
        self.info_group = QGroupBox("Informations station", tab)
        info_form = QFormLayout(self.info_group)
        info_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.model_value = QLabel("—", self.info_group)
        self.serial_value = QLabel("—", self.info_group)
        self.firmware_value = QLabel("—", self.info_group)
        self.port_value = QLabel("—", self.info_group)
        self.baud_value = QLabel("—", self.info_group)
        self.protocol_value = QLabel("—", self.info_group)
        self.protocol_value.setWordWrap(True)
        self.feedback_value = QLabel("—", self.info_group)
        info_form.addRow("Modèle :", self.model_value)
        info_form.addRow("Numéro de série :", self.serial_value)
        info_form.addRow("Firmware :", self.firmware_value)
        info_form.addRow("Port :", self.port_value)
        info_form.addRow("Vitesse :", self.baud_value)
        info_form.addRow("Protocole :", self.protocol_value)
        info_form.addRow("Retour de poinçon :", self.feedback_value)
        left.addWidget(self.info_group)

        # -- heure ----------------------------------------------------------
        self.time_group = QGroupBox("Heure", tab)
        time_form = QFormLayout(self.time_group)
        time_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.station_time_value = QLabel("—", self.time_group)
        self.station_time_value.setToolTip(
            "Heure relevée lors de la dernière lecture de la configuration.")
        self.pc_time_value = QLabel("—", self.time_group)
        self.delta_value = QLabel("—", self.time_group)
        time_form.addRow("Heure de la station :", self.station_time_value)
        time_form.addRow("Heure du PC :", self.pc_time_value)
        time_form.addRow("Écart :", self.delta_value)
        self.set_time_btn = QPushButton("Régler sur l'heure du PC", self.time_group)
        self.set_time_btn.setToolTip(
            "Écrire l'heure locale du PC dans la station, puis vérifier le résultat")
        time_form.addRow(self.set_time_btn)
        time_hint = QLabel(
            "La station stocke l'heure locale, sans fuseau horaire ni changement "
            "d'heure automatique.", self.time_group)
        time_hint.setWordWrap(True)
        time_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        time_form.addRow(time_hint)
        left.addWidget(self.time_group)
        left.addStretch(1)

        # -- mode -----------------------------------------------------------
        self.mode_group = QGroupBox("Mode de la station", tab)
        mode_layout = QVBoxLayout(self.mode_group)
        self.mode_combo = QComboBox(self.mode_group)
        self.mode_combo.setToolTip(
            "Le mode Poste de contrôle (0x02) inscrit un poinçon ; "
            "Vérification (0x0A) ne poinçonne pas.")
        for value in sorted(MODES):
            label = "0x%02X — %s" % (value, MODE_DISPLAY.get(value, MODES[value]))
            self.mode_combo.addItem(label, value)
        mode_layout.addWidget(self.mode_combo)
        mode_hint = QLabel(
            "Changer de mode n'efface ni la mémoire de la station ni les "
            "poinçons déjà inscrits dans les puces.", self.mode_group)
        mode_hint.setWordWrap(True)
        mode_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        mode_layout.addWidget(mode_hint)
        right.addWidget(self.mode_group)

        # -- code du poste --------------------------------------------------
        self.code_group = QGroupBox("Code du poste", tab)
        code_layout = QVBoxLayout(self.code_group)
        code_row = QHBoxLayout()
        code_row.addWidget(QLabel("Code (1 à 1023) :", self.code_group))
        self.code_spin = QSpinBox(self.code_group)
        self.code_spin.setRange(1, 1023)
        self.code_spin.setValue(1)
        self.code_spin.setFixedWidth(110)
        code_row.addWidget(self.code_spin)
        code_row.addStretch(1)
        code_layout.addLayout(code_row)
        self.code_hint = QLabel("", self.code_group)
        self.code_hint.setWordWrap(True)
        self.code_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        code_layout.addWidget(self.code_hint)
        right.addWidget(self.code_group)

        # -- liaison --------------------------------------------------------
        self.liaison_group = QGroupBox("Vitesse de liaison", tab)
        liaison_form = QFormLayout(self.liaison_group)
        liaison_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.baud_current_value = QLabel("—", self.liaison_group)
        self.baud_combo = QComboBox(self.liaison_group)
        for baud in (4800, 38400):
            self.baud_combo.addItem("%s bauds" % _fmt_int(baud), baud)
        self.baud_btn = QPushButton("Changer la vitesse", self.liaison_group)
        self.baud_btn.setToolTip("La station bascule immédiatement à la nouvelle vitesse")
        liaison_form.addRow("Vitesse actuelle :", self.baud_current_value)
        liaison_form.addRow("Nouvelle vitesse :", self.baud_combo)
        liaison_form.addRow(self.baud_btn)
        liaison_hint = QLabel(
            "La liaison est automatiquement rétablie après le changement.",
            self.liaison_group)
        liaison_hint.setWordWrap(True)
        liaison_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        liaison_form.addRow(liaison_hint)
        right.addWidget(self.liaison_group)

        # -- actions --------------------------------------------------------
        actions = QWidget(tab)
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(0, 0, 0, 0)
        self.apply_btn = QPushButton("Appliquer le mode et le code", actions)
        self.apply_btn.setToolTip(
            "N'écrit que les valeurs différentes de la configuration actuelle")
        self.beep_btn = QPushButton("Faire biper", actions)
        action_layout.addWidget(self.apply_btn, 1)
        action_layout.addWidget(self.beep_btn)
        right.addWidget(actions)
        right.addStretch(1)

        self._update_code_hint()
        return tab

    def _build_memory_tab(self):
        tab = QWidget(self)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        summary = QGroupBox("Mémoire de la station", tab)
        summary_layout = QVBoxLayout(summary)
        self.memory_count_value = QLabel("—", summary)
        self.memory_count_value.setStyleSheet("font-size: 15pt; font-weight: 600;")
        self.memory_detail_value = QLabel("—", summary)
        self.memory_detail_value.setStyleSheet("color: %s;" % GREY)
        self.memory_progress = QProgressBar(summary)
        self.memory_progress.setRange(0, 1)
        self.memory_progress.setValue(0)
        self.memory_progress.setTextVisible(True)
        self.memory_progress.setFixedHeight(20)
        self.memory_overflow_value = QLabel("Débordement mémoire : —", summary)
        summary_layout.addWidget(self.memory_count_value)
        summary_layout.addWidget(self.memory_detail_value)
        summary_layout.addWidget(self.memory_progress)
        summary_layout.addWidget(self.memory_overflow_value)
        outer.addWidget(summary)

        toolbar = QHBoxLayout()
        self.memory_read_btn = QPushButton("Lire la mémoire", tab)
        self.memory_read_btn.setToolTip("Lire les poinçons enregistrés dans la station")
        self.memory_detail_btn = QPushButton("Détail de la fiche…", tab)
        self.memory_detail_btn.setToolTip(
            "Afficher le détail des poinçons de la fiche sélectionnée")
        self.memory_export_btn = QPushButton("Exporter en CSV…", tab)
        self.memory_export_btn.setToolTip(
            "Relire la mémoire puis l'enregistrer dans un fichier CSV")
        self.memory_export_detail_btn = QPushButton(
            "Exporter le détail…", tab)
        self.memory_export_detail_btn.setToolTip(
            "Exporter une ligne par poinçon des fiches de lecture")
        self.memory_erase_btn = QPushButton("Effacer la mémoire…", tab)
        self.memory_erase_btn.setToolTip("Effacer définitivement les poinçons de la station")
        self.memory_erase_btn.setStyleSheet("QPushButton { color: %s; }" % RED)
        toolbar.addWidget(self.memory_read_btn)
        toolbar.addWidget(self.memory_detail_btn)
        toolbar.addWidget(self.memory_export_btn)
        toolbar.addWidget(self.memory_export_detail_btn)
        toolbar.addWidget(self.memory_erase_btn)
        toolbar.addStretch(1)
        outer.addLayout(toolbar)

        self.memory_note = QLabel(
            "Le code du poste n'est pas stocké dans chaque enregistrement "
            "de 8 octets. Le code affiché dans l'onglet Configuration est le "
            "réglage actuel de la station ; il ne permet pas de savoir quel "
            "poste a enregistré chaque passage.", tab)
        self.memory_note.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        self.memory_note.setWordWrap(True)
        outer.addWidget(self.memory_note)

        self.memory_table_info = QLabel(
            "Aucun enregistrement chargé. Cliquez sur « Lire la mémoire ».", tab)
        self.memory_table_info.setStyleSheet("color: %s;" % GREY)
        outer.addWidget(self.memory_table_info)

        self.memory_table = QTableView(tab)
        self.memory_table.setModel(self._proxy)
        self.memory_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._setup_memory_table(self.memory_table)
        header = self.memory_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        self.readout_table = QTableView(tab)
        self.readout_table.setModel(self._readout_proxy)
        self.readout_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._setup_memory_table(self.readout_table)
        readout_header = self.readout_table.horizontalHeader()
        for column in range(len(ReadoutTableModel.HEADERS) - 1):
            readout_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents)
        readout_header.setSectionResizeMode(
            len(ReadoutTableModel.HEADERS) - 1,
            QHeaderView.ResizeMode.Stretch)

        self.memory_stack = QStackedWidget(tab)
        self.memory_stack.addWidget(self.memory_table)
        self.memory_stack.addWidget(self.readout_table)
        outer.addWidget(self.memory_stack, 1)

        self.memory_hint = QLabel(
            "Export CSV : puce, date, heure et éventuelle erreur.", tab)
        self.memory_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        self.memory_hint.setWordWrap(True)
        outer.addWidget(self.memory_hint)
        return tab

    def _setup_memory_table(self, table):
        table.setSortingEnabled(True)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)

    def _build_card_tab(self):
        tab = QWidget(self)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        read_group = QGroupBox("Lecture d'une puce", tab)
        read_layout = QVBoxLayout(read_group)
        read_buttons = QHBoxLayout()
        self.card_read_btn = QPushButton("Attendre une puce", read_group)
        self.card_read_btn.setToolTip(
            "Passer la station en mode Lecture (0x05) puis attendre "
            "l'insertion d'une puce")
        self.card_cancel_btn = QPushButton("Annuler la lecture", read_group)
        self.card_cancel_btn.setToolTip(
            "Interrompre l'attente ou la lecture de puce en cours")
        self.card_cancel_btn.setEnabled(False)
        read_buttons.addWidget(self.card_read_btn)
        read_buttons.addWidget(self.card_cancel_btn)
        read_buttons.addStretch(1)
        read_layout.addLayout(read_buttons)

        self.card_status_label = QLabel(
            "Aucune lecture en cours. Cliquez sur « Attendre une puce », "
            "puis insérez la puce dans la station.", read_group)
        self.card_status_label.setWordWrap(True)
        self.card_status_label.setStyleSheet("color: %s;" % GREY)
        read_layout.addWidget(self.card_status_label)

        read_hint = QLabel(
            "La lecture exige le mode Lecture (0x05) avec le protocole étendu "
            "et le handshake. Le mode est appliqué automatiquement après "
            "confirmation.", read_group)
        read_hint.setWordWrap(True)
        read_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
        read_layout.addWidget(read_hint)
        outer.addWidget(read_group)

        summary = QGroupBox("Puce lue", tab)
        summary_grid = QGridLayout(summary)
        summary_grid.setHorizontalSpacing(12)
        summary_grid.setVerticalSpacing(6)
        self.card_number_value = QLabel("—", summary)
        self.card_generation_value = QLabel("—", summary)
        self.card_series_value = QLabel("—", summary)
        self.card_punches_value = QLabel("—", summary)
        self.card_clear_value = QLabel("—", summary)
        self.card_check_value = QLabel("—", summary)
        self.card_start_value = QLabel("—", summary)
        self.card_finish_value = QLabel("—", summary)
        summary_pairs = (
            ("Numéro :", self.card_number_value),
            ("Génération :", self.card_generation_value),
            ("Série :", self.card_series_value),
            ("Poinçons :", self.card_punches_value),
            ("Effacement :", self.card_clear_value),
            ("Vérification :", self.card_check_value),
            ("Départ :", self.card_start_value),
            ("Arrivée :", self.card_finish_value),
        )
        for index, (title, widget) in enumerate(summary_pairs):
            row, column = divmod(index, 2)
            summary_grid.addWidget(QLabel(title, summary), row, column * 2)
            summary_grid.addWidget(widget, row, column * 2 + 1)
        for column in range(2):
            summary_grid.setColumnStretch(column * 2 + 1, 1)
        outer.addWidget(summary)

        self.holder_group = QGroupBox("Porteur de la puce", tab)
        self.holder_group.setToolTip(
            "Prénom et nom lus dans la puce. Ces données personnelles ne "
            "sont pas écrites dans le journal.")
        holder_grid = QGridLayout(self.holder_group)
        holder_grid.setHorizontalSpacing(12)
        holder_grid.setVerticalSpacing(6)
        self.card_last_name_value = QLabel("—", self.holder_group)
        self.card_first_name_value = QLabel("—", self.holder_group)
        for row, (title, widget) in enumerate((
                ("Nom :", self.card_last_name_value),
                ("Prénom :", self.card_first_name_value))):
            holder_grid.addWidget(QLabel(title, self.holder_group), row, 0)
            holder_grid.addWidget(widget, row, 1)
        holder_grid.setColumnStretch(1, 1)
        self.holder_group.hide()
        outer.addWidget(self.holder_group)

        self.siac_group = QGroupBox("Informations SIAC (Air+)", tab)
        siac_grid = QGridLayout(self.siac_group)
        siac_grid.setHorizontalSpacing(12)
        siac_grid.setVerticalSpacing(6)
        self.siac_clear_value = QLabel("—", self.siac_group)
        self.siac_start_value = QLabel("—", self.siac_group)
        self.siac_finish_value = QLabel("—", self.siac_group)
        self.siac_battery_date_value = QLabel("—", self.siac_group)
        self.siac_hw_value = QLabel("—", self.siac_group)
        self.siac_sw_value = QLabel("—", self.siac_group)
        self.siac_battery_value = QLabel("—", self.siac_group)
        self.siac_low_battery_value = QLabel("—", self.siac_group)
        siac_pairs = (
            ("Effacement (réserve) :", self.siac_clear_value),
            ("Départ (réserve) :", self.siac_start_value),
            ("Arrivée (réserve) :", self.siac_finish_value),
            ("Pile (date) :", self.siac_battery_date_value),
            ("Version matérielle :", self.siac_hw_value),
            ("Version logicielle :", self.siac_sw_value),
            ("Tension pile :", self.siac_battery_value),
            ("Pile faible :", self.siac_low_battery_value),
        )
        for index, (title, widget) in enumerate(siac_pairs):
            row, column = divmod(index, 2)
            siac_grid.addWidget(QLabel(title, self.siac_group), row, column * 2)
            siac_grid.addWidget(widget, row, column * 2 + 1)
        for column in range(2):
            siac_grid.setColumnStretch(column * 2 + 1, 1)
        self.siac_group.hide()
        outer.addWidget(self.siac_group)

        punches_group = QGroupBox("Poinçons", tab)
        punches_layout = QVBoxLayout(punches_group)
        punch_header = QHBoxLayout()
        self.card_punches_info = QLabel("Aucune puce lue.", punches_group)
        self.card_punches_info.setStyleSheet("color: %s;" % GREY)
        self.card_blocks_btn = QPushButton("Blocs bruts…", punches_group)
        self.card_blocks_btn.setToolTip(
            "Afficher le contenu hexadécimal des blocs lus dans la puce")
        self.card_blocks_btn.setEnabled(False)
        punch_header.addWidget(self.card_punches_info)
        punch_header.addStretch(1)
        punch_header.addWidget(self.card_blocks_btn)
        punches_layout.addLayout(punch_header)

        self.card_table = QTableView(punches_group)
        self.card_table.setModel(self._card_model)
        self.card_table.setAlternatingRowColors(True)
        self.card_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.card_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.card_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.card_table.verticalHeader().setVisible(False)
        card_header = self.card_table.horizontalHeader()
        card_header.setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        card_header.setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        card_header.setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents)
        card_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        punches_layout.addWidget(self.card_table, 1)
        outer.addWidget(punches_group, 1)

        self.card_issues_label = QLabel("", tab)
        self.card_issues_label.setWordWrap(True)
        self.card_issues_label.setStyleSheet(
            "color: %s; font-size: 9pt;" % ORANGE)
        self.card_issues_label.hide()
        outer.addWidget(self.card_issues_label)
        return tab

    def _build_log_tab(self):
        tab = QWidget(self)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        toolbar = QHBoxLayout()
        self.debug_check = QCheckBox("Afficher les trames échangées", tab)
        self.debug_check.setToolTip(
            "Journaliser les trames hexadécimales envoyées à la station et reçues d'elle")
        self.clear_log_btn = QPushButton("Effacer le journal", tab)
        toolbar.addWidget(self.debug_check)
        toolbar.addStretch(1)
        toolbar.addWidget(self.clear_log_btn)
        outer.addLayout(toolbar)

        self.log_view = QPlainTextEdit(tab)
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        fixed.setPointSize(9)
        self.log_view.setFont(fixed)
        outer.addWidget(self.log_view, 1)
        return tab

    def _connect_view_signals(self):
        self.connect_btn.clicked.connect(self._request_connect)
        self.port_combo.lineEdit().returnPressed.connect(self._request_connect)
        self.disconnect_btn.clicked.connect(lambda: self.disconnectRequested.emit())
        self.refresh_ports_btn.clicked.connect(lambda: self.portsRefreshRequested.emit())
        self.refresh_btn.clicked.connect(lambda: self.refreshRequested.emit())
        self.apply_btn.clicked.connect(self._request_apply)
        self.set_time_btn.clicked.connect(lambda: self.timeSyncRequested.emit())
        self.baud_btn.clicked.connect(self._request_baud_change)
        self.beep_btn.clicked.connect(lambda: self.beepRequested.emit())
        self.memory_read_btn.clicked.connect(lambda: self.memoryReadRequested.emit())
        self.memory_detail_btn.clicked.connect(
            self._show_selected_readout_detail)
        self.memory_export_btn.clicked.connect(lambda: self.memoryExportRequested.emit())
        self.memory_export_detail_btn.clicked.connect(
            lambda: self.memoryExportDetailRequested.emit())
        self.memory_erase_btn.clicked.connect(lambda: self.memoryEraseRequested.emit())
        self.readout_table.doubleClicked.connect(
            self._show_readout_detail_at)
        self.readout_table.selectionModel().selectionChanged.connect(
            lambda *_: self._update_actions())
        self.card_read_btn.clicked.connect(lambda: self.cardReadRequested.emit())
        self.card_cancel_btn.clicked.connect(lambda: self.cardCancelRequested.emit())
        self.card_blocks_btn.clicked.connect(self._show_card_blocks)
        self.debug_check.toggled.connect(self.debugToggled)
        self.clear_log_btn.clicked.connect(self.log_view.clear)
        self.code_spin.valueChanged.connect(self._update_code_hint)
        self.baud_combo.currentIndexChanged.connect(self._update_actions)
        self.port_combo.currentTextChanged.connect(self._update_actions)

    # ------------------------------------------------------------- actions --
    def selected_port(self):
        data = self.port_combo.currentData()
        if data:
            return str(data)
        text = self.port_combo.currentText().strip()
        return text.split("  —  ")[0].strip()

    def _request_connect(self):
        port = self.selected_port()
        if not port:
            QMessageBox.warning(self, "Port série",
                                "Sélectionnez ou saisissez un port série.")
            return
        self.connectRequested.emit(port)

    def _request_apply(self):
        mode = self.mode_combo.currentData()
        if mode is None:
            return
        self.applyRequested.emit(int(mode), int(self.code_spin.value()))

    def _request_baud_change(self):
        baud = self.baud_combo.currentData()
        if baud is None:
            return
        self.baudChangeRequested.emit(int(baud))

    # ------------------------------------------------------- mises à jour --
    def set_ports(self, ports, preferred=None):
        current = preferred or self.selected_port()
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        for device, description in ports:
            label = "%s  —  %s" % (device, description) if description else device
            self.port_combo.addItem(label, device)
        if current:
            index = self.port_combo.findData(current)
            if index >= 0:
                self.port_combo.setCurrentIndex(index)
            else:
                self.port_combo.setEditText(current)
        elif self.port_combo.count():
            self.port_combo.setCurrentIndex(0)
        self.port_combo.blockSignals(False)
        self._update_actions()

    def set_connection_state(self, connected):
        self._connected = bool(connected)
        if not self._connected:
            self._port = ""
            self._baud = None
            self._config = {}
            self._station_time = None
            self._config_read_at = None
            self._card_waiting = False
            self._clear_station_info()
            self._clear_memory_summary()
            self._clear_card()
            self._memory_model.clear()
            self._readout_model.clear()
            self.memory_note.setVisible(True)
            self.memory_stack.setCurrentWidget(self.memory_table)
            self._update_memory_table_info([])
            self.memory_hint.setText(
                "Export CSV : puce, date, heure et éventuelle erreur.")
            self._update_clock()
        self._update_actions()
        self._update_connection_indicator()

    def set_connection_info(self, port, baud):
        self._port = port or ""
        self._baud = baud
        self.port_value.setText(self._port or "—")
        self.baud_value.setText(("%s bauds" % _fmt_int(baud)) if baud else "—")
        self.baud_current_value.setText(
            ("%s bauds" % _fmt_int(baud)) if baud else "—")
        if baud is not None:
            index = self.baud_combo.findData(baud)
            if index >= 0:
                self.baud_combo.blockSignals(True)
                self.baud_combo.setCurrentIndex(index)
                self.baud_combo.blockSignals(False)
        if port:
            self.port_combo.setEditText(port)
        self._update_actions()

    def apply_config(self, cfg, port=None, baud=None):
        if not cfg:
            self._clear_station_info()
            self._clear_memory_summary()
            return
        self._config = dict(cfg)
        if port is not None:
            self._port = port
        if baud is not None:
            self._baud = baud
        self._apply_station_info(cfg)
        self._apply_memory_summary(cfg)

        self._station_time = cfg.get("time")
        self._config_read_at = (datetime.datetime.now()
                                if self._station_time is not None else None)
        if self._station_time is not None:
            self.station_time_value.setText(
                self._station_time.strftime("%d/%m/%Y %H:%M:%S"))
        else:
            self.station_time_value.setText("—")
        self._update_clock()

        mode = cfg.get("mode")
        if mode is not None:
            index = self.mode_combo.findData(mode)
            if index < 0:
                self.mode_combo.addItem(
                    "0x%02X — Inconnu" % mode, mode)
                index = self.mode_combo.count() - 1
            self.mode_combo.setCurrentIndex(index)

        code = cfg.get("code")
        if code is not None:
            self.code_spin.blockSignals(True)
            self.code_spin.setValue(int(code))
            self.code_spin.blockSignals(False)
            self._update_code_hint()

        if self._baud is not None:
            self.baud_current_value.setText(
                "%s bauds" % _fmt_int(self._baud))
        else:
            self.baud_current_value.setText("—")
        self._update_actions()

    def _apply_station_info(self, cfg):
        model_id = cfg.get("model")
        if model_id is None:
            self.model_value.setText("—")
        else:
            name = MODELS.get(model_id)
            self.model_value.setText(
                "%s (0x%04X)" % (name, model_id) if name
                else "Inconnu (0x%04X)" % model_id)

        serial_no = cfg.get("serial")
        self.serial_value.setText(str(serial_no) if serial_no is not None else "—")
        firmware = cfg.get("firmware")
        self.firmware_value.setText(firmware or "—")
        self.port_value.setText(self._port or "—")
        self.baud_value.setText(
            ("%s bauds" % _fmt_int(self._baud)) if self._baud else "—")

        parts = [
            "Étendu : %s" % ("oui" if cfg.get("ext_proto") else "non"),
            "Envoi auto : %s" % ("oui" if cfg.get("auto_send") else "non"),
            "Handshake : %s" % ("oui" if cfg.get("handshake") else "non"),
        ]
        if cfg.get("pw_access"):
            parts.append("Mot de passe : oui")
        self.protocol_value.setText(" · ".join(parts))

        self.feedback_value.setText(
            "Optique : %s · Sonore : %s"
            % ("oui" if cfg.get("optical") else "non",
               "oui" if cfg.get("audible") else "non"))

    def _apply_memory_summary(self, cfg):
        count = cfg.get("backup_count")
        mem_kb = cfg.get("mem_kb")

        if is_readout_mode(cfg.get("mode")):
            if count is None:
                self.memory_count_value.setText("Mémoire de lecture")
                self.memory_detail_value.setText(
                    "La station n'a pas communiqué l'état de sa mémoire.")
                self.memory_progress.hide()
                self.memory_progress.setRange(0, 1)
                self.memory_progress.setValue(0)
                self.memory_progress.setFormat("")
            else:
                count = int(count)
                end_ptr = int(cfg.get("backup_end") or 0x100)
                used = max(0, end_ptr - 0x100)
                self.memory_count_value.setText(
                    "%s unités de 8 octets" % _fmt_int(count))
                capacity = (max(0, (int(mem_kb) * 1024 - 0x100) // 8)
                            if mem_kb else None)
                if capacity:
                    percent = 100.0 * count / capacity
                    self.memory_detail_value.setText(
                        "Capacité : %s · %s %% du potentiel · %s octets utilisés"
                        % (_fmt_int(capacity),
                           ("%.1f" % percent).replace(".", ","),
                           _fmt_int(used)))
                    self.memory_progress.show()
                    self.memory_progress.setRange(0, capacity)
                    self.memory_progress.setValue(min(count, capacity))
                    self.memory_progress.setFormat(
                        ("%.1f %% du potentiel" % percent).replace(".", ","))
                else:
                    self.memory_detail_value.setText(
                        "%s octets utilisés · fiches de lecture de puces, "
                        "pas des poinçons" % _fmt_int(used))
                    self.memory_progress.hide()
                    self.memory_progress.setRange(0, 1)
                    self.memory_progress.setValue(0)
                    self.memory_progress.setFormat("")
            self.memory_note.setVisible(False)
            self.memory_stack.setCurrentWidget(self.readout_table)
            self._update_readout_table_info(self._readout_model.records())
            self.memory_hint.setText(
                "Les fiches sont exportées sans les noms (Identité : oui/non). "
                "« Détail de la fiche… » affiche les poinçons ; les doublons "
                "sont conservés et l'effacement est définitif.")
            self._apply_memory_overflow(cfg)
            return

        if count is None:
            self.memory_count_value.setText("Indisponible")
            self.memory_detail_value.setText(
                "La station n'a pas communiqué l'état de sa mémoire.")
            self.memory_progress.hide()
            self.memory_overflow_value.setText("Débordement mémoire : —")
            self.memory_overflow_value.setStyleSheet("color: %s;" % GREY)
            self.memory_stack.setCurrentWidget(self.memory_table)
            self._update_memory_table_info(self._memory_model.records())
            return

        count = int(count)
        plural = count != 1
        self.memory_count_value.setText(
            "%s poinçon%s" % (_fmt_int(count), "s" if plural else ""))
        self.memory_progress.show()
        if mem_kb:
            capacity = max(0, (int(mem_kb) * 1024 - 0x100) // 8)
        else:
            capacity = None

        if capacity:
            percent = 100.0 * count / capacity
            self.memory_detail_value.setText(
                "Capacité : %s · %s %% du potentiel"
                % (_fmt_int(capacity), ("%.1f" % percent).replace(".", ",")))
            self.memory_progress.setRange(0, capacity)
            self.memory_progress.setValue(min(count, capacity))
            self.memory_progress.setFormat(
                ("%.1f %% du potentiel" % percent).replace(".", ","))
        else:
            self.memory_detail_value.setText("Capacité inconnue")
            self.memory_progress.setRange(0, 1)
            self.memory_progress.setValue(0)
            self.memory_progress.setFormat("")

        self._apply_memory_overflow(cfg)
        self.memory_note.setVisible(True)
        self.memory_stack.setCurrentWidget(self.memory_table)
        self.memory_hint.setText(
            "Export CSV : puce, date, heure et éventuelle erreur.")
        self._update_memory_table_info(self._memory_model.records())

    def _apply_memory_overflow(self, cfg):
        overflow = cfg.get("mem_overflow")
        if overflow is None:
            self.memory_overflow_value.setText("Débordement mémoire : —")
            self.memory_overflow_value.setStyleSheet("color: %s;" % GREY)
        elif overflow:
            self.memory_overflow_value.setText("Débordement mémoire : OUI")
            self.memory_overflow_value.setStyleSheet(
                "color: %s; font-weight: 600;" % RED)
        else:
            self.memory_overflow_value.setText("Débordement mémoire : non")
            self.memory_overflow_value.setStyleSheet("color: %s;" % GREY)

    def set_memory_records(self, records):
        self._memory_model.set_records(records)
        self.memory_note.setVisible(True)
        self.memory_stack.setCurrentWidget(self.memory_table)
        self._update_memory_table_info(records)
        self.memory_hint.setText(
            "Export CSV : puce, date, heure et éventuelle erreur.")
        self._update_actions()
        if records:
            self.memory_table.scrollToTop()

    def _update_memory_table_info(self, records):
        if not records:
            self.memory_table_info.setText(
                "Aucun enregistrement chargé. Cliquez sur « Lire la mémoire ».")
            return
        errors = sum(1 for record in records if record.get("error"))
        text = "%s enregistrement%s affiché%s" % (
            _fmt_int(len(records)),
            "s" if len(records) > 1 else "",
            "s" if len(records) > 1 else "")
        if errors:
            text += " · %s en erreur" % _fmt_int(errors)
        self.memory_table_info.setText(text)

    def set_readout_records(self, records):
        self._readout_model.set_records(records)
        self._update_actions()
        if not is_readout_mode(self._config.get("mode")):
            return
        self.memory_note.setVisible(False)
        self.memory_stack.setCurrentWidget(self.readout_table)
        if records:
            self.memory_count_value.setText(
                "%s fiche%s de lecture"
                % (_fmt_int(len(records)), "s" if len(records) > 1 else ""))
        self._update_readout_table_info(records)
        self.memory_hint.setText(
            "Les fiches sont exportées sans les noms (Identité : oui/non). "
            "« Détail de la fiche… » affiche les poinçons ; les doublons "
            "sont conservés et l'effacement est définitif.")
        if records:
            self.readout_table.scrollToTop()

    def _update_readout_table_info(self, records):
        if not records:
            self.memory_table_info.setText(
                "Aucune fiche de lecture chargée. "
                "Cliquez sur « Lire la mémoire ».")
            return
        problems = sum(1 for record in records if record.problem_text())
        text = "%s fiche%s de lecture affichée%s" % (
            _fmt_int(len(records)),
            "s" if len(records) > 1 else "",
            "s" if len(records) > 1 else "")
        if problems:
            text += " · %s avec problème" % _fmt_int(problems)
        self.memory_table_info.setText(text)

    def _readout_record_at(self, proxy_index):
        if not proxy_index.isValid():
            return None, None
        source = self._readout_proxy.mapToSource(proxy_index)
        if not source.isValid():
            return None, None
        records = self._readout_model.records()
        if not 0 <= source.row() < len(records):
            return None, None
        return records[source.row()], source.row() + 1

    def _show_selected_readout_detail(self):
        index = self.readout_table.currentIndex()
        if not index.isValid():
            self.set_status("Sélectionnez d'abord une fiche de lecture.")
            return
        self._show_readout_detail_at(index)

    def _show_readout_detail_at(self, proxy_index):
        record, rank = self._readout_record_at(proxy_index)
        if record is None:
            return
        self._show_readout_detail(record, rank)

    def _show_readout_detail(self, record, record_index):
        card = record.card
        dialog = QDialog(self)
        dialog.setWindowTitle(
            "Détail de la fiche — 0x%06X" % record.address)
        dialog.resize(820, 560)
        layout = QVBoxLayout(dialog)

        title = QLabel(
            "Fiche %d · %s" % (record_index, record.label()), dialog)
        title.setStyleSheet("font-weight: 600;")
        layout.addWidget(title)

        summary = QGridLayout()
        summary.setHorizontalSpacing(12)
        summary.setVerticalSpacing(6)
        summary_pairs = (
            ("Adresse", "0x%06X" % record.address),
            ("Taille", "%d octets (0x%X)" % (record.size, record.size)),
            ("Puce", _fmt_int(card.number) if card is not None else "—"),
            ("Génération", (record.generation.label
                            if record.generation else "inconnue")),
            ("Compteur", (str(card.counter)
                          if card is not None and card.counter is not None
                          else "—")),
            ("Identité", ("oui" if record.holder_present
                          else ("non" if card is not None else "—"))),
            ("Poinçons", (str(record.punch_count)
                          if card is not None else "—")),
        )
        for index, (label_text, value) in enumerate(summary_pairs):
            row, column = divmod(index, 2)
            summary.addWidget(QLabel(label_text + " :", dialog),
                              row, column * 2)
            summary.addWidget(QLabel(value, dialog), row, column * 2 + 1)
        for column in range(2):
            summary.setColumnStretch(column * 2 + 1, 1)
        layout.addLayout(summary)

        times = QGridLayout()
        times.setHorizontalSpacing(12)
        times.setVerticalSpacing(6)
        time_pairs = (
            ("Effacement", card.clear if card is not None else None),
            ("Vérification", card.check if card is not None else None),
            ("Départ", card.start if card is not None else None),
            ("Arrivée", card.finish if card is not None else None),
        )
        for index, (label_text, value) in enumerate(time_pairs):
            row, column = divmod(index, 2)
            times.addWidget(QLabel(label_text + " :", dialog),
                            row, column * 2)
            value_label = QLabel("—", dialog)
            if value is not None:
                value_label.setText(value.clock_text())
                value_label.setToolTip(value.tooltip())
            times.addWidget(value_label, row, column * 2 + 1)
        for column in range(2):
            times.setColumnStretch(column * 2 + 1, 1)
        layout.addLayout(times)

        if card is not None and card.siac is not None:
            voltage = card.siac.battery_voltage
            battery = ("—" if voltage is None
                       else ("%.2f V" % voltage).replace(".", ","))
            if card.siac.low_battery is True:
                battery += " · pile faible"
            layout.addWidget(QLabel("Pile SIAC : %s" % battery, dialog))

        problems = record.detail_problem_text()
        if problems:
            problem_label = QLabel("Remarques : %s" % problems, dialog)
            problem_label.setWordWrap(True)
            problem_label.setStyleSheet("color: %s;" % ORANGE)
            layout.addWidget(problem_label)

        if card is None:
            empty = QLabel(
                "Cette fiche n'a pas pu être décodée. Aucun poinçon "
                "n'est disponible.", dialog)
            empty.setWordWrap(True)
            layout.addWidget(empty)
        elif not card.punches:
            layout.addWidget(
                QLabel("Aucun poinçon enregistré sur cette fiche.", dialog))
        else:
            punch_model = ReadoutPunchTableModel(dialog)
            punch_model.set_punches(card.punches)
            table = QTableView(dialog)
            table.setModel(punch_model)
            table.setAlternatingRowColors(True)
            table.setSelectionBehavior(
                QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(
                QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(
                QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            header = table.horizontalHeader()
            header.setSectionResizeMode(
                0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(
                1, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(
                2, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(
                3, QHeaderView.ResizeMode.Stretch)
            layout.addWidget(table, 1)
            info = QLabel(
                "Le numéro de poste est celui enregistré dans le poinçon. "
                "La date n'est affichée que si la puce l'a stockée (tCard).",
                dialog)
            info.setStyleSheet("color: %s; font-size: 9pt;" % GREY)
            info.setWordWrap(True)
            layout.addWidget(info)

        buttons = QDialogButtonBox(dialog)
        export_btn = buttons.addButton(
            "Exporter cette fiche…", QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        export_request = []

        def request_export():
            filename = self.ask_save_filename(
                default_readout_record_filename(record),
                "Exporter cette fiche de lecture", parent=dialog)
            if filename:
                export_request.append((record, record_index, filename))
                dialog.accept()

        export_btn.clicked.connect(request_export)
        layout.addWidget(buttons)
        dialog.exec()
        if export_request:
            self.readoutRecordExportRequested.emit(*export_request[0])

    def _clear_station_info(self):
        for label in (self.model_value, self.serial_value, self.firmware_value,
                      self.port_value, self.baud_value, self.protocol_value,
                      self.feedback_value, self.station_time_value,
                      self.baud_current_value):
            label.setText("—")
        self.delta_value.setText("—")
        self.delta_value.setStyleSheet("")
        self.code_spin.blockSignals(True)
        self.code_spin.setValue(1)
        self.code_spin.blockSignals(False)
        self._update_code_hint()

    def _clear_memory_summary(self):
        self.memory_count_value.setText("—")
        self.memory_detail_value.setText("—")
        self.memory_progress.hide()
        self.memory_progress.setRange(0, 1)
        self.memory_progress.setValue(0)
        self.memory_overflow_value.setText("Débordement mémoire : —")
        self.memory_overflow_value.setStyleSheet("color: %s;" % GREY)

    def set_busy(self, busy):
        self._busy = bool(busy)
        self._progress.setVisible(self._busy)
        self._update_actions()
        self._update_connection_indicator()

    def set_status(self, message):
        self._status_label.setText(message)

    def append_log(self, message):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText("[%s] %s" % (stamp, message))

    def show_error(self, message):
        QMessageBox.critical(self, "Erreur", message)

    def show_export_result(self, filename, count):
        plural = count != 1
        QMessageBox.information(
            self, "Export terminé",
            "%s enregistrement%s exporté%s dans :\n\n%s"
            % (_fmt_int(count), "s" if plural else "",
               "s" if plural else "", filename))

    def show_detail_export_result(self, filename, record_count, punch_count):
        records = _fmt_int(record_count)
        punches = _fmt_int(punch_count)
        records_plural = record_count != 1
        punches_plural = punch_count != 1
        QMessageBox.information(
            self, "Export détaillé terminé",
            "%s fiche%s de lecture · %s poinçon%s exporté%s dans :\n\n%s"
            % (records, "s" if records_plural else "",
               punches, "s" if punches_plural else "",
               "s" if (records_plural or punches_plural) else "",
               filename))

    def ask_save_filename(self, default_name,
                          title="Exporter la mémoire de la station",
                          parent=None):
        filename, _selected = QFileDialog.getSaveFileName(
            parent if parent is not None else self, title,
            str(Path(default_name)),
            "Fichiers CSV (*.csv);;Tous les fichiers (*)")
        if not filename:
            return None
        if not Path(filename).suffix:
            filename += ".csv"
        return filename

    def ask_erase_confirmation(self, count, readout=False):
        if readout:
            detail = (
                "La station contient %s unité%s de 8 octets, soit ses fiches "
                "de lecture.\n\nL'effacement supprimera définitivement ces "
                "fiches."
                % (_fmt_int(count), "s" if count > 1 else ""))
        else:
            detail = (
                "La station contient %s poinçon%s."
                % (_fmt_int(count), "s" if count > 1 else ""))
        text, accepted = QInputDialog.getText(
            self, "Effacer la mémoire",
            detail + "\n\nCette opération est irréversible.\n"
            "Tapez EFFACER pour confirmer :",
            QLineEdit.EchoMode.Normal, "")
        return accepted and text.strip().upper() == "EFFACER"

    def ask_baud_change(self, current, target):
        answer = QMessageBox.question(
            self, "Changer la vitesse de liaison",
            "Passer la station de %s à %s bauds ?\n\n"
            "La station bascule immédiatement ; la liaison sera "
            "automatiquement rétablie."
            % (_fmt_int(current or 0), _fmt_int(target)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def ask_readout_mode(self, current_mode):
        if current_mode is None:
            current = "inconnu"
        else:
            current = "0x%02X — %s" % (
                current_mode,
                MODE_DISPLAY.get(current_mode,
                                 MODES.get(current_mode, "inconnu")))
        answer = QMessageBox.question(
            self, "Passer en mode Lecture",
            "La lecture d'une puce exige le mode Lecture (0x05).\n\n"
            "Mode actuel : %s\n\n"
            "Passer la station en mode Lecture ?" % current,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        return answer == QMessageBox.StandardButton.Yes

    # ---------------------------------------------------------------- puce --
    def set_card_waiting(self, waiting):
        self._card_waiting = bool(waiting)
        self._update_actions()

    def set_card_status(self, message, level="info"):
        colors = {"success": GREEN, "warning": ORANGE, "error": RED}
        color = colors.get(level, GREY)
        weight = "600" if level in ("success", "warning", "error") else "400"
        self.card_status_label.setText(message)
        self.card_status_label.setStyleSheet(
            "color: %s; font-weight: %s;" % (color, weight))

    def show_card(self, readout):
        self._card = readout
        self.card_number_value.setText(_fmt_int(readout.number))
        self.card_generation_value.setText(readout.generation.label)
        self.card_series_value.setText(
            "0x%02X" % readout.series if readout.series is not None else "—")

        punches = len(readout.punches)
        plural = punches > 1
        text = "%d poinçon%s" % (punches, "s" if plural else "")
        if readout.counter is not None:
            text += " · compteur : %d" % readout.counter
        self.card_punches_value.setText(text)

        self._set_card_time(self.card_clear_value, readout.clear)
        self._set_card_time(self.card_check_value, readout.check)
        self._set_card_time(self.card_start_value, readout.start)
        self._set_card_time(self.card_finish_value, readout.finish)

        self._card_model.set_punches(readout.punches)
        if punches:
            self.card_punches_info.setText(
                "%d poinçon%s enregistré%s sur cette puce."
                % (punches, "s" if plural else "", "s" if plural else ""))
        else:
            self.card_punches_info.setText(
                "Aucun poinçon enregistré sur cette puce.")
        self.card_blocks_btn.setEnabled(bool(readout.blocks))
        self._apply_holder(readout.holder)
        self._apply_siac(readout.siac)

        if readout.issues:
            self.card_issues_label.setText(
                "Remarques : " + " · ".join(readout.issues))
            self.card_issues_label.show()
        else:
            self.card_issues_label.clear()
            self.card_issues_label.hide()
        self.card_table.scrollToTop()
        self._update_actions()

    @staticmethod
    def _set_card_time(label, value):
        if value is None:
            label.setText("—")
            label.setToolTip("")
        else:
            label.setText(value.display())
            label.setToolTip(value.tooltip())

    def _apply_holder(self, holder):
        if holder is None:
            self.holder_group.hide()
            self.card_last_name_value.setText("—")
            self.card_first_name_value.setText("—")
            return
        self.holder_group.show()
        self.card_last_name_value.setText(holder.last_name or "—")
        self.card_first_name_value.setText(holder.first_name or "—")

    def _apply_siac(self, siac):
        if siac is None:
            self.siac_group.hide()
            return
        self.siac_group.show()
        self._set_card_time(self.siac_clear_value, siac.clear_reserve)
        self._set_card_time(self.siac_start_value, siac.start_reserve)
        self._set_card_time(self.siac_finish_value, siac.finish_reserve)
        self.siac_battery_date_value.setText(
            siac.battery_date.strftime("%d/%m/%Y")
            if siac.battery_date is not None else "—")
        self.siac_hw_value.setText("0x%04X" % siac.hw_version)
        self.siac_sw_value.setText("0x%04X" % siac.sw_version)
        if siac.battery_voltage is None:
            self.siac_battery_value.setText("—")
            self.siac_battery_value.setToolTip("")
        else:
            voltage = ("%.2f" % siac.battery_voltage).replace(".", ",")
            raw = ("0x%02X" % siac.battery_raw
                   if siac.battery_raw is not None else "—")
            self.siac_battery_value.setText("%s V (%s)" % (voltage, raw))
            self.siac_battery_value.setToolTip(
                "Mesure brute : %s\n"
                "Tension = 1,90 V + 0,09 V × valeur\n"
                "Seuils indicatifs : < 2,44 V inutilisable, "
                "< 2,72 V à remplacer, jusqu'à 3,07 V normal."
                % raw)
        if siac.low_battery is None:
            text, style = "—", ""
        elif siac.low_battery:
            text, style = "OUI", "color: %s; font-weight: 600;" % RED
        else:
            text, style = "non", ""
        self.siac_low_battery_value.setText(text)
        self.siac_low_battery_value.setStyleSheet(style)

    def _clear_card(self):
        self._card = None
        self._card_model.clear()
        for label in (self.card_number_value, self.card_generation_value,
                      self.card_series_value, self.card_punches_value,
                      self.card_clear_value, self.card_check_value,
                      self.card_start_value, self.card_finish_value,
                      self.card_last_name_value, self.card_first_name_value,
                      self.siac_clear_value, self.siac_start_value,
                      self.siac_finish_value, self.siac_battery_date_value,
                      self.siac_hw_value, self.siac_sw_value,
                      self.siac_battery_value, self.siac_low_battery_value):
            label.setText("—")
            label.setToolTip("")
        self.holder_group.hide()
        self.siac_low_battery_value.setStyleSheet("")
        self.siac_group.hide()
        self.card_punches_info.setText("Aucune puce lue.")
        self.card_blocks_btn.setEnabled(False)
        self.card_issues_label.clear()
        self.card_issues_label.hide()
        self.card_status_label.setText(
            "Aucune lecture en cours. Cliquez sur « Attendre une puce », "
            "puis insérez la puce dans la station.")
        self.card_status_label.setStyleSheet("color: %s;" % GREY)

    def _show_card_blocks(self):
        if self._card is None or not self._card.blocks:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(
            "Blocs bruts — puce %s" % _fmt_int(self._card.number))
        dialog.resize(760, 560)
        layout = QVBoxLayout(dialog)
        header = QLabel(
            "Puce %s (%s) · %d bloc%s de 128 octets"
            % (_fmt_int(self._card.number), self._card.generation.label,
               len(self._card.blocks),
               "s" if len(self._card.blocks) > 1 else ""), dialog)
        layout.addWidget(header)
        view = QPlainTextEdit(dialog)
        view.setReadOnly(True)
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        fixed.setPointSize(9)
        view.setFont(fixed)
        view.setPlainText(_format_blocks(self._card.blocks))
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    # ------------------------------------------------------------- détail --
    def _update_code_hint(self):
        value = self.code_spin.value()
        if value > 255:
            self.code_hint.setText(
                "⚠ Les puces SI5 ne mémorisent que les codes inférieurs "
                "ou égaux à 255.")
            self.code_hint.setStyleSheet("color: %s; font-size: 9pt;" % ORANGE)
        else:
            self.code_hint.setText(
                "Codes de 1 à 1023 ; ≤ 255 pour rester compatible avec les puces SI5.")
            self.code_hint.setStyleSheet("color: %s; font-size: 9pt;" % GREY)

    def _update_clock(self):
        now = datetime.datetime.now()
        self.pc_time_value.setText(now.strftime("%d/%m/%Y %H:%M:%S"))
        if self._station_time is None or self._config_read_at is None:
            self.delta_value.setText("—")
            self.delta_value.setStyleSheet("")
            return
        delta = (self._station_time - self._config_read_at).total_seconds()
        if abs(delta) < 0.5:
            self.delta_value.setText("0 s")
        else:
            self.delta_value.setText("%+d s" % round(delta))
        color = GREEN if abs(delta) <= 2 else ORANGE
        self.delta_value.setStyleSheet("color: %s; font-weight: 600;" % color)

    def _update_actions(self):
        connected = self._connected
        busy = self._busy
        usable = connected and not busy
        can_choose_port = not connected and not busy

        self.port_combo.setEnabled(can_choose_port)
        self.refresh_ports_btn.setEnabled(can_choose_port)
        self.connect_btn.setEnabled(can_choose_port and bool(self.selected_port()))
        self.disconnect_btn.setEnabled(connected and not busy)
        self.refresh_btn.setEnabled(usable)

        for group in (self.info_group, self.mode_group, self.code_group,
                      self.time_group, self.liaison_group):
            group.setEnabled(usable)
        self.apply_btn.setEnabled(usable)
        self.beep_btn.setEnabled(usable)

        readout = is_readout_mode(self._config.get("mode"))
        selection = self.readout_table.selectionModel()
        has_readout_selection = bool(
            selection is not None and selection.hasSelection())
        self.memory_note.setVisible(not readout)
        self.memory_read_btn.setEnabled(usable)
        self.memory_export_btn.setEnabled(usable)
        self.memory_export_detail_btn.setEnabled(usable and readout)
        self.memory_detail_btn.setEnabled(
            usable and readout and has_readout_selection)
        self.memory_erase_btn.setEnabled(
            usable and bool(self._config.get("backup_count")))
        if readout:
            self.memory_read_btn.setToolTip(
                "Lire les fiches de lecture enregistrées dans la station")
            self.memory_export_btn.setToolTip(
                "Relire les fiches de lecture puis les enregistrer en CSV")
            self.memory_export_detail_btn.setToolTip(
                "Exporter une ligne par poinçon des fiches de lecture")
            self.memory_detail_btn.setToolTip(
                "Afficher le détail des poinçons de la fiche sélectionnée"
                if has_readout_selection
                else "Sélectionnez une fiche dans le tableau")
            self.memory_erase_btn.setToolTip(
                "Effacer définitivement les fiches de lecture de la station")
        else:
            self.memory_read_btn.setToolTip(
                "Lire les poinçons enregistrés dans la station")
            self.memory_export_btn.setToolTip(
                "Relire la mémoire puis l'enregistrer dans un fichier CSV")
            self.memory_export_detail_btn.setToolTip(
                "Disponible en mode Lecture")
            self.memory_detail_btn.setToolTip(
                "Disponible en mode Lecture")
            self.memory_erase_btn.setToolTip(
                "Effacer définitivement les poinçons de la station")

        self.card_read_btn.setEnabled(usable)
        self.card_cancel_btn.setEnabled(self._card_waiting)

        target_baud = self.baud_combo.currentData()
        self.baud_btn.setEnabled(
            usable and target_baud is not None and target_baud != self._baud)

    def _update_connection_indicator(self):
        if self._busy:
            text, color = "En cours…", ORANGE
        elif self._connected:
            text, color = "Connecté", GREEN
        else:
            text, color = "Déconnecté", RED
        self.connection_status.setText("● " + text)
        self.connection_status.setStyleSheet(
            "color: %s; font-weight: 600;" % color)
