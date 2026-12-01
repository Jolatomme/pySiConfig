# -*- coding: utf-8 -*-
"""Contrôleur principal : relie la vue au modèle, sans logique matérielle."""

from __future__ import annotations

from PySide6.QtCore import QObject

from ..models.station import is_readout_mode


class MainController(QObject):
    """Câble les signaux de la vue et les signaux du modèle."""

    def __init__(self, model, view, parent=None):
        super().__init__(parent)
        self._model = model
        self._view = view
        self._connect_signals()
        self._load_ports()
        self._view.set_connection_state(False)
        self._view.set_status(
            "Prêt. Sélectionnez un port série puis cliquez sur « Connecter ».")

    # -- câblage -------------------------------------------------------------
    def _connect_signals(self):
        view = self._view
        model = self._model

        view.connectRequested.connect(self._on_connect)
        view.disconnectRequested.connect(model.disconnect_station)
        view.refreshRequested.connect(model.refresh_config)
        view.portsRefreshRequested.connect(self._on_refresh_ports)
        view.applyRequested.connect(model.apply_settings)
        view.timeSyncRequested.connect(model.sync_time)
        view.baudChangeRequested.connect(self._on_baud_change)
        view.beepRequested.connect(model.beep)
        view.memoryReadRequested.connect(model.read_memory)
        view.memoryExportRequested.connect(self._on_export_memory)
        view.memoryExportDetailRequested.connect(
            self._on_export_readout_detail)
        view.readoutRecordExportRequested.connect(
            self._on_export_readout_record)
        view.memoryEraseRequested.connect(self._on_erase_memory)
        view.cardReadRequested.connect(self._on_read_card)
        view.cardCancelRequested.connect(model.cancel_card_read)
        view.debugToggled.connect(model.set_debug)

        model.connectedChanged.connect(self._on_connected_changed)
        model.connectionInfoChanged.connect(view.set_connection_info)
        model.configChanged.connect(self._on_config_changed)
        model.memoryChanged.connect(view.set_memory_records)
        model.readoutMemoryChanged.connect(view.set_readout_records)
        model.cardWaitChanged.connect(view.set_card_waiting)
        model.cardReady.connect(view.show_card)
        model.cardStatus.connect(view.set_card_status)
        model.busyChanged.connect(view.set_busy)
        model.logMessage.connect(view.append_log)
        model.statusMessage.connect(view.set_status)
        model.errorOccurred.connect(self._on_error)
        model.exportFinished.connect(self._on_export_finished)
        model.readoutDetailExported.connect(
            self._on_readout_detail_exported)
        model.readoutRecordExported.connect(
            self._on_readout_record_exported)

    # -- slots ---------------------------------------------------------------
    def _load_ports(self):
        ports = self._model.list_ports()
        self._view.set_ports(ports)

    def _on_refresh_ports(self):
        ports = self._model.list_ports()
        self._view.set_ports(ports)
        if ports:
            self._view.set_status("%d port(s) série détecté(s)." % len(ports))
        else:
            self._view.set_status(
                "Aucun port série détecté. Branchez la station et son "
                "adaptateur USB-série.")

    def _on_connect(self, port):
        self._model.connect_to(port)

    def _on_connected_changed(self, connected):
        self._view.set_connection_state(connected)
        if not connected:
            self._view.set_status("Station déconnectée.")

    def _on_config_changed(self, config):
        if config:
            self._view.apply_config(
                config, self._model.port, self._model.baud)
        else:
            self._view.apply_config({})

    def _on_baud_change(self, baud):
        current = self._model.baud
        if current == baud:
            self._view.set_status(
                "La liaison est déjà à %s bauds." % baud)
            return
        if self._view.ask_baud_change(current, baud):
            self._model.change_baud(baud)

    def _on_export_memory(self):
        filename = self._view.ask_save_filename(
            self._model.default_export_name())
        if filename:
            self._model.export_memory(filename)

    def _on_export_readout_detail(self):
        filename = self._view.ask_save_filename(
            self._model.default_readout_detail_name(),
            "Exporter le détail des fiches de lecture")
        if filename:
            self._model.export_readout_detail(filename)

    def _on_export_readout_record(self, record, record_index, filename):
        self._model.export_readout_record(record, record_index, filename)

    def _on_erase_memory(self):
        count = self._model.backup_count
        if count is None:
            self._view.set_status(
                "Impossible de déterminer l'état de la mémoire. "
                "Actualisez d'abord l'état de la station.")
            return
        if count == 0:
            self._view.set_status("La mémoire de la station est déjà vide.")
            return
        readout = is_readout_mode(self._model.config.get("mode"))
        if self._view.ask_erase_confirmation(count, readout):
            self._model.erase_memory()

    def _on_read_card(self):
        mode = self._model.config.get("mode")
        if not is_readout_mode(mode) and not self._view.ask_readout_mode(mode):
            self._view.set_status(
                "Lecture de puce annulée : la station doit être en mode "
                "Lecture (0x05).")
            return
        self._model.read_card()

    def _on_error(self, message):
        self._view.show_error(message)
        first_line = message.splitlines()[0] if message else "erreur inconnue"
        self._view.set_status("Erreur : %s" % first_line)

    def _on_export_finished(self, filename, count):
        self._view.show_export_result(filename, count)

    def _on_readout_detail_exported(self, filename, record_count, punch_count):
        self._view.show_detail_export_result(
            filename, record_count, punch_count)

    def _on_readout_record_exported(self, filename, punch_count):
        self._view.show_detail_export_result(filename, 1, punch_count)

    # -- arrêt ---------------------------------------------------------------
    def shutdown(self):
        self._model.shutdown()
