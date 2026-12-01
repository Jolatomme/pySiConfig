# -*- coding: utf-8 -*-
"""Modèle applicatif de la station.

Le dialogue série est bloquant : il est exécuté dans un thread dédié
(``StationWorker``) pour ne jamais figer l'interface. ``StationModel`` expose
un état observable (connexion, configuration, mémoire) au contrôleur et à la
vue, uniquement par signaux Qt.
"""

from __future__ import annotations

import datetime
import threading
import time

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, Signal, Slot

from .card import CardError, decode_card, decode_card_number
from .readout_backup import (
    export_readout_csv,
    export_readout_punches_csv,
    parse_readout_backup,
)
from .station import (
    C_GET_SI6,
    C_GET_SI9,
    C_SI5_DET,
    C_SI6_DET,
    C_SI9_DET,
    C_SI_REM,
    O_SI6_BLOCKS,
    SiError,
    TracedSiStation,
    available_ports,
    default_export_filename,
    default_readout_detail_filename,
    default_readout_filename,
    default_readout_record_filename,
    export_backup_csv,
    is_readout_mode,
)

CARD_WAIT_SECONDS = 120


class StationWorker(QObject):
    """Exécute les commandes série dans son propre thread."""

    connected = Signal(str, int)          # port, bauds
    disconnected = Signal()
    configReady = Signal(dict)
    memoryReady = Signal(list)
    readoutMemoryReady = Signal(list)
    exportFinished = Signal(str, int)     # chemin, nombre d'enregistrements
    readoutDetailExported = Signal(str, int, int)  # chemin, fiches, poinçons
    cardWaitChanged = Signal(bool)
    cardReady = Signal(object)            # CardReadout
    cardStatus = Signal(str, str)         # message, niveau
    busyChanged = Signal(bool)
    logMessage = Signal(str)
    statusMessage = Signal(str)
    errorOccurred = Signal(str)

    def __init__(self):
        super().__init__()
        self._station = None
        self._debug = False
        self._cancel = threading.Event()

    # -- utilitaires ---------------------------------------------------------
    def request_cancel(self):
        """Demande l'arrêt de l'attente de puce (appelable depuis la vue)."""
        self._cancel.set()

    def reset_cancel(self):
        self._cancel.clear()

    @Slot(bool)
    def set_debug(self, enabled):
        self._debug = bool(enabled)
        self.logMessage.emit("Journal des trames %s."
                             % ("activé" if self._debug else "désactivé"))

    def _trace(self, direction, frame):
        if self._debug:
            self.logMessage.emit("%s %s" % (direction, frame))

    def _log(self, message):
        self.logMessage.emit(message)

    def _status(self, message):
        self.statusMessage.emit(message)

    def _card_status(self, message, level="info"):
        self.cardStatus.emit(message, level)

    def _error(self, message):
        self.logMessage.emit("Erreur : %s" % message)
        self.errorOccurred.emit(message)

    def _require_station(self):
        if self._station is None:
            raise SiError("aucune station connectée")
        return self._station

    def _open_station(self, port):
        self._station = TracedSiStation(port, trace=self._trace)
        return self._station

    def _close_station(self):
        if self._station is not None:
            self._station.close()
            self._station = None

    def _try_refresh(self):
        """Après une erreur, tente de remonter l'état réel de la station."""
        if self._station is None:
            return
        try:
            self.configReady.emit(self._station.read_config())
        except Exception:
            pass

    def _load_readout_memory(self, station):
        self._log("Lecture des fiches de lecture…")
        records = parse_readout_backup(station.read_backup_raw())
        self._log("%d fiche(s) de lecture trouvée(s)." % len(records))
        return records

    def _load_memory(self, station):
        cfg = station.read_config()
        if is_readout_mode(cfg.get("mode")):
            raise SiError(
                "la station est en mode Lecture : sa mémoire contient des "
                "fiches de lecture de puces, pas des poinçons. La lecture, "
                "l'export et l'effacement des poinçons ne sont pas disponibles "
                "dans ce mode ; utilisez SPORTident Config+ pour les fiches "
                "de lecture.")
        count = cfg.get("backup_count")
        if count is None:
            raise SiError("impossible de lire la taille de la mémoire de la station")
        self._log("Lecture de la mémoire (%d poinçon(s))…" % count)
        records = station.read_backup()
        cfg = station.read_config()
        self.configReady.emit(cfg)
        self.memoryReady.emit(records)
        return records

    # -- connexion -----------------------------------------------------------
    @Slot(str)
    def connect_station(self, port):
        self.busyChanged.emit(True)
        try:
            self._close_station()
            self._log("Connexion à %s…" % port)
            station = self._open_station(port)
            baud = station.handshake()
            self._log("Dialogue établi à %d bauds." % baud)
            cfg = station.read_config()
            self.connected.emit(port, baud)
            self.configReady.emit(cfg)
            self._log("Configuration de la station lue.")
            self._status("Connecté à %s (%d bauds)." % (port, baud))
        except Exception as exc:
            self._close_station()
            self._error("connexion impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot()
    def disconnect_station(self):
        self.busyChanged.emit(True)
        try:
            was_open = self._station is not None
            self._close_station()
            self.disconnected.emit()
            if was_open:
                self._log("Station déconnectée.")
                self._status("Station déconnectée.")
        finally:
            self.busyChanged.emit(False)

    @Slot()
    def refresh_config(self):
        self.busyChanged.emit(True)
        try:
            station = self._require_station()
            cfg = station.read_config()
            self.configReady.emit(cfg)
            self._log("État de la station actualisé.")
            self._status("État de la station actualisé.")
        except Exception as exc:
            self._error("lecture de la configuration impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    # -- configuration -------------------------------------------------------
    @Slot(int, int)
    def apply_settings(self, mode, code):
        """Applique le code puis le mode, en ne réécrivant que les différences."""
        self.busyChanged.emit(True)
        station = None
        try:
            station = self._require_station()
            cfg = station.read_config()
            changed = False

            if code != cfg.get("code"):
                self._log("Réglage du code du poste sur %d…" % code)
                station.set_code(code)
                time.sleep(0.2)
                actual = station.read_config().get("code")
                if actual != code:
                    raise SiError("la station annonce le code %s au lieu de %d"
                                  % (actual, code))
                self._log("Code du poste réglé sur %d." % actual)
                changed = True

            if mode != cfg.get("mode"):
                self._log("Changement de mode : 0x%02X -> 0x%02X…"
                          % (cfg.get("mode", 0), mode))
                station.set_mode(mode)
                time.sleep(0.2)
                actual = station.read_config().get("mode")
                if actual != mode:
                    raise SiError("la station annonce le mode 0x%02X au lieu de 0x%02X"
                                  % (actual or 0, mode))
                self._log("Mode réglé sur 0x%02X." % actual)
                changed = True

            if changed:
                station.beep(1)
                self._status("Configuration appliquée.")
            else:
                self._status("Aucune modification : la station est déjà à jour.")

            self.configReady.emit(station.read_config())
        except Exception as exc:
            if station is not None:
                self._try_refresh()
            self._error("application de la configuration impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot()
    def sync_time(self):
        self.busyChanged.emit(True)
        station = None
        try:
            station = self._require_station()
            now = datetime.datetime.now()
            self._log("Réglage de l'heure de la station sur %s…"
                      % now.strftime("%d/%m/%Y %H:%M:%S"))
            station.set_time(now)
            time.sleep(0.2)
            cfg = station.read_config()
            actual = cfg.get("time")
            if actual is None:
                raise SiError("impossible de relire l'heure de la station")
            delta = (actual - datetime.datetime.now()).total_seconds()
            if abs(delta) > 2:
                raise SiError("la station annonce %s (écart %+d s)"
                              % (actual.strftime("%d/%m/%Y %H:%M:%S"),
                                 round(delta)))
            station.beep(1)
            self.configReady.emit(cfg)
            self._log("Heure réglée : %s." % actual.strftime("%d/%m/%Y %H:%M:%S"))
            self._status("Heure de la station réglée sur celle du PC.")
        except Exception as exc:
            if station is not None:
                self._try_refresh()
            self._error("réglage de l'heure impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot(int)
    def change_baud(self, baud):
        self.busyChanged.emit(True)
        station = None
        try:
            station = self._require_station()
            current = station.baudrate
            if current == baud:
                self._status("La liaison est déjà à %d bauds." % baud)
                return

            port = station.port
            self._log("Changement de vitesse : %d -> %d bauds…" % (current, baud))
            station.set_baud(baud)
            time.sleep(0.3)
            station.close()
            self._station = None

            station = self._open_station(port)
            actual = station.handshake()
            if actual != baud:
                raise SiError("la station répond à %d bauds au lieu de %d"
                              % (actual, baud))
            cfg = station.read_config()
            self.connected.emit(port, actual)
            self.configReady.emit(cfg)
            self._log("Liaison rétablie à %d bauds." % actual)
            self._status("Vitesse de liaison réglée sur %d bauds." % actual)
        except Exception as exc:
            # La station a pu basculer avant que la liaison ne soit rétablie :
            # on ferme le port et on laisse l'utilisateur se reconnecter.
            self._close_station()
            self.disconnected.emit()
            self._error("changement de vitesse impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot()
    def beep(self):
        self.busyChanged.emit(True)
        try:
            station = self._require_station()
            station.beep(1)
            self._log("Bip envoyé à la station.")
            self._status("Bip envoyé.")
        except Exception as exc:
            self._error("émission du bip impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    # -- mémoire -------------------------------------------------------------
    @Slot()
    def read_memory(self):
        self.busyChanged.emit(True)
        try:
            station = self._require_station()
            cfg = station.read_config()
            if is_readout_mode(cfg.get("mode")):
                self.configReady.emit(cfg)
                records = self._load_readout_memory(station)
                self.readoutMemoryReady.emit(records)
                self._log("%d fiche(s) de lecture lue(s)." % len(records))
                self._status("%d fiche(s) de lecture lue(s)." % len(records))
            else:
                records = self._load_memory(station)
                self._log("%d enregistrement(s) lu(s)." % len(records))
                self._status("%d enregistrement(s) lu(s)." % len(records))
        except Exception as exc:
            self._error("lecture de la mémoire impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot(str)
    def export_memory(self, filename):
        self.busyChanged.emit(True)
        try:
            station = self._require_station()
            cfg = station.read_config()
            if is_readout_mode(cfg.get("mode")):
                self.configReady.emit(cfg)
                records = self._load_readout_memory(station)
                export_readout_csv(records, filename)
                self.readoutMemoryReady.emit(records)
                self._log("%d fiche(s) de lecture exportée(s) dans %s."
                          % (len(records), filename))
            else:
                records = self._load_memory(station)
                export_backup_csv(records, filename)
                self._log("%d enregistrement(s) exporté(s) dans %s."
                          % (len(records), filename))
            self.exportFinished.emit(filename, len(records))
            self._status("Export terminé : %s" % filename)
        except Exception as exc:
            self._error("export de la mémoire impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot(str)
    def export_readout_detail(self, filename):
        self.busyChanged.emit(True)
        try:
            station = self._require_station()
            cfg = station.read_config()
            if not is_readout_mode(cfg.get("mode")):
                raise SiError(
                    "l'export détaillé n'est disponible qu'en mode Lecture")
            self.configReady.emit(cfg)
            records = self._load_readout_memory(station)
            export_readout_punches_csv(records, filename)
            self.readoutMemoryReady.emit(records)
            punch_count = sum(record.punch_count for record in records)
            self._log("%d fiche(s) / %d poinçon(s) exporté(s) dans %s."
                      % (len(records), punch_count, filename))
            self.readoutDetailExported.emit(
                filename, len(records), punch_count)
            self._status("Export détaillé terminé : %s" % filename)
        except Exception as exc:
            self._error("export détaillé impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    @Slot()
    def erase_memory(self):
        self.busyChanged.emit(True)
        station = None
        try:
            station = self._require_station()
            cfg = station.read_config()
            readout = is_readout_mode(cfg.get("mode"))
            count = cfg.get("backup_count")
            if count is None:
                raise SiError("impossible de lire l'état de la mémoire")
            if count == 0:
                self.memoryReady.emit([])
                self.readoutMemoryReady.emit([])
                self._status("La mémoire de la station est déjà vide.")
                return

            if readout:
                self._log("Effacement de %d unité(s) de 8 octets "
                          "(fiches de lecture)…" % count)
            else:
                self._log("Effacement de %d poinçon(s)…" % count)
            station.erase_backup()
            time.sleep(0.3)
            cfg = station.read_config()
            remaining = cfg.get("backup_count")
            if remaining is None:
                raise SiError("impossible de vérifier la mémoire après effacement")
            if remaining:
                if readout:
                    raise SiError("la station annonce encore %d unité(s) "
                                  "de 8 octets" % remaining)
                raise SiError("la station annonce encore %d poinçon(s)" % remaining)

            station.beep(1)
            self.memoryReady.emit([])
            self.readoutMemoryReady.emit([])
            self.configReady.emit(cfg)
            self._log("Mémoire de la station effacée.")
            self._status("Mémoire de la station effacée.")
        except Exception as exc:
            if station is not None:
                self._try_refresh()
            self._error("effacement de la mémoire impossible : %s" % exc)
        finally:
            self.busyChanged.emit(False)

    # -- puce SI -------------------------------------------------------------
    def _read_card_blocks(self, station, generation):
        """Lit les blocs nécessaires selon la génération de la puce."""
        blocks = {}

        def read(command, block):
            if self._cancel.is_set():
                raise CardError("lecture annulée")
            self._log("Lecture du bloc %d…" % block)
            blocks[block] = station.read_card_block(command, block)

        key = generation.key
        if key == "SI5":
            if self._cancel.is_set():
                raise CardError("lecture annulée")
            blocks[0] = station.read_si5_image()
        elif key in ("SI6", "SI6*"):
            all_blocks = key == "SI6*"
            if not all_blocks:
                try:
                    raw = station.get_sys(O_SI6_BLOCKS, 1)
                except SiError:
                    all_blocks = False
                else:
                    all_blocks = bool(raw) and raw[0] == 0xFF
            order = (0, 6, 7, 2, 3, 4, 5) if all_blocks else (0, 6, 7)
            for block in order:
                read(C_GET_SI6, block)
        elif key in ("SI8", "SI9", "pCard", "tCard"):
            for block in (0, 1):
                read(C_GET_SI9, block)
        elif key in ("SI10", "SI11"):
            for block in (0, 1, 4, 5, 6, 7):
                read(C_GET_SI9, block)
        elif key == "SIAC":
            read(C_GET_SI9, 0)
            # Le bloc 1 complète la zone du porteur (128 octets à partir de
            # l'offset 0x20). Son absence ne doit pas empêcher la lecture.
            try:
                read(C_GET_SI9, 1)
            except SiError as exc:
                self._log("Bloc 1 SIAC non lu : %s" % exc)
            try:
                read(C_GET_SI9, 3)
            except SiError as exc:
                self._log("Bloc 3 SIAC non lu : %s" % exc)
            count = blocks[0][22] if len(blocks[0]) > 22 else 0
            needed = min(4, (count + 31) // 32)
            for block in range(4, 4 + needed):
                read(C_GET_SI9, block)
        else:
            raise CardError(
                "génération non prise en charge : %s" % generation.label)
        return blocks

    @Slot()
    def read_card(self):
        """Attend une puce en mode Lecture, la lit et la décode."""
        self.busyChanged.emit(True)
        self.cardWaitChanged.emit(True)
        self._card_status(
            "En attente d'une puce… Insérez la puce dans la station.", "info")
        self._status("En attente d'une puce…")
        station = None
        try:
            station = self._require_station()
            cfg = station.ensure_readout_mode()
            self.configReady.emit(cfg)
            self._log("Station en mode Lecture, en attente d'une puce…")
            deadline = time.monotonic() + CARD_WAIT_SECONDS

            while True:
                if self._cancel.is_set():
                    self._log("Attente de puce annulée.")
                    self._card_status("Lecture annulée.", "warning")
                    self._status("Lecture de puce annulée.")
                    return
                if time.monotonic() >= deadline:
                    self._log(
                        "Aucune puce détectée avant la fin du délai d'attente.")
                    self._card_status(
                        "Aucune puce détectée. Réessayez en insérant la "
                        "puce après avoir cliqué sur « Attendre une puce ».",
                        "warning")
                    self._status("Aucune puce détectée.")
                    return

                event = station.read_event()
                if event is None:
                    continue
                command, data = event

                if command == C_SI_REM:
                    self._log("Puce retirée.")
                    continue
                if command not in (C_SI5_DET, C_SI6_DET, C_SI9_DET):
                    self._log(
                        "Trame 0x%02X ignorée pendant l'attente." % command)
                    continue

                raw = bytes(data[:4])
                if len(raw) < 4:
                    raise SiError("trame d'insertion de puce incomplète")
                number, generation = decode_card_number(raw)
                self._log("Puce %d (%s) détectée."
                          % (number, generation.label))
                self._card_status(
                    "Puce %d (%s) détectée. Lecture…"
                    % (number, generation.label), "info")
                if generation.key == "fCard":
                    raise CardError(
                        "les puces fCard ne sont pas prises en charge")

                blocks = self._read_card_blocks(station, generation)
                readout = decode_card(
                    generation, blocks, insert_raw=raw)
                try:
                    station.ack_card()
                except Exception as exc:
                    # L'image est déjà décodée : on l'affiche quand même.
                    self._log("Acquittement de la puce impossible : %s" % exc)

                self.cardReady.emit(readout)
                self._log(
                    "Puce %d (%s) lue : %d poinçon(s), blocs %s."
                    % (number, generation.label, len(readout.punches),
                       ", ".join(str(block) for block in readout.blocks)))
                for issue in readout.issues:
                    self._log("  remarque : %s" % issue)
                self._card_status(
                    "Puce %d (%s) lue : %d poinçon(s)."
                    % (number, generation.label, len(readout.punches)),
                    "success")
                self._status(
                    "Puce %d (%s) lue : %d poinçon(s)."
                    % (number, generation.label, len(readout.punches)))
                return

        except CardError as exc:
            if self._cancel.is_set():
                self._log("Lecture de puce annulée.")
                self._card_status("Lecture annulée.", "warning")
                self._status("Lecture de puce annulée.")
            else:
                if station is not None:
                    self._try_refresh()
                self._log("Lecture de puce impossible : %s" % exc)
                self._card_status(
                    "Lecture impossible : %s" % exc, "error")
                self.errorOccurred.emit(
                    "lecture de la puce impossible : %s" % exc)
        except Exception as exc:
            if station is not None:
                self._try_refresh()
            self._card_status("Lecture impossible : %s" % exc, "error")
            self._error("lecture de la puce impossible : %s" % exc)
        finally:
            self.cardWaitChanged.emit(False)
            self.busyChanged.emit(False)

    # -- arrêt ---------------------------------------------------------------
    @Slot()
    def shutdown(self):
        self._close_station()


class StationModel(QObject):
    """État observable de la station et façade vers le thread série."""

    connectedChanged = Signal(bool)
    connectionInfoChanged = Signal(str, int)
    configChanged = Signal(dict)
    memoryChanged = Signal(list)
    readoutMemoryChanged = Signal(list)
    exportFinished = Signal(str, int)
    readoutDetailExported = Signal(str, int, int)
    readoutRecordExported = Signal(str, int)
    cardWaitChanged = Signal(bool)
    cardReady = Signal(object)
    cardStatus = Signal(str, str)
    busyChanged = Signal(bool)
    logMessage = Signal(str)
    statusMessage = Signal(str)
    errorOccurred = Signal(str)

    _connectRequested = Signal(str)
    _disconnectRequested = Signal()
    _refreshRequested = Signal()
    _applyRequested = Signal(int, int)
    _timeSyncRequested = Signal()
    _baudChangeRequested = Signal(int)
    _beepRequested = Signal()
    _readMemoryRequested = Signal()
    _exportMemoryRequested = Signal(str)
    _exportReadoutDetailRequested = Signal(str)
    _eraseMemoryRequested = Signal()
    _readCardRequested = Signal()
    _debugRequested = Signal(bool)
    _shutdownRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._connected = False
        self._port = ""
        self._baud = None
        self._config = {}
        self._records = []
        self._readout_records = []

        self._thread = QThread(self)
        self._thread.setObjectName("SportidentStation")
        self._worker = StationWorker()
        self._worker.moveToThread(self._thread)
        self._thread.finished.connect(self._worker.deleteLater)

        self._connectRequested.connect(self._worker.connect_station)
        self._disconnectRequested.connect(self._worker.disconnect_station)
        self._refreshRequested.connect(self._worker.refresh_config)
        self._applyRequested.connect(self._worker.apply_settings)
        self._timeSyncRequested.connect(self._worker.sync_time)
        self._baudChangeRequested.connect(self._worker.change_baud)
        self._beepRequested.connect(self._worker.beep)
        self._readMemoryRequested.connect(self._worker.read_memory)
        self._exportMemoryRequested.connect(self._worker.export_memory)
        self._exportReadoutDetailRequested.connect(
            self._worker.export_readout_detail)
        self._eraseMemoryRequested.connect(self._worker.erase_memory)
        self._readCardRequested.connect(self._worker.read_card)
        self._debugRequested.connect(self._worker.set_debug)
        self._shutdownRequested.connect(self._worker.shutdown)

        self._worker.connected.connect(self._on_connected)
        self._worker.disconnected.connect(self._on_disconnected)
        self._worker.configReady.connect(self._on_config_ready)
        self._worker.memoryReady.connect(self._on_memory_ready)
        self._worker.readoutMemoryReady.connect(self._on_readout_ready)
        self._worker.exportFinished.connect(self.exportFinished)
        self._worker.readoutDetailExported.connect(
            self.readoutDetailExported)
        self._worker.cardWaitChanged.connect(self.cardWaitChanged)
        self._worker.cardReady.connect(self.cardReady)
        self._worker.cardStatus.connect(self.cardStatus)
        self._worker.busyChanged.connect(self.busyChanged)
        self._worker.logMessage.connect(self.logMessage)
        self._worker.statusMessage.connect(self.statusMessage)
        self._worker.errorOccurred.connect(self.errorOccurred)

        self._thread.start()

    # -- état ----------------------------------------------------------------
    @property
    def is_connected(self):
        return self._connected

    @property
    def port(self):
        return self._port

    @property
    def baud(self):
        return self._baud

    @property
    def config(self):
        return dict(self._config)

    @property
    def records(self):
        return list(self._records)

    @property
    def backup_count(self):
        return self._config.get("backup_count")

    @staticmethod
    def list_ports():
        return available_ports()

    def default_export_name(self):
        if is_readout_mode(self._config.get("mode")):
            return default_readout_filename(self._config)
        return default_export_filename(self._config)

    def default_readout_detail_name(self):
        return default_readout_detail_filename(self._config)

    def default_readout_record_name(self, record):
        return default_readout_record_filename(record)

    # -- actions -------------------------------------------------------------
    def _dispatch(self, signal, *args):
        """Bloque immédiatement les commandes, sans attendre le thread série."""
        self.busyChanged.emit(True)
        signal.emit(*args)

    def connect_to(self, port):
        self._dispatch(self._connectRequested, port)

    def disconnect_station(self):
        self._dispatch(self._disconnectRequested)

    def refresh_config(self):
        self._dispatch(self._refreshRequested)

    def apply_settings(self, mode, code):
        self._dispatch(self._applyRequested, int(mode), int(code))

    def sync_time(self):
        self._dispatch(self._timeSyncRequested)

    def change_baud(self, baud):
        self._dispatch(self._baudChangeRequested, int(baud))

    def beep(self):
        self._dispatch(self._beepRequested)

    def read_memory(self):
        self._dispatch(self._readMemoryRequested)

    def export_memory(self, filename):
        self._dispatch(self._exportMemoryRequested, filename)

    def export_readout_detail(self, filename):
        self._dispatch(self._exportReadoutDetailRequested, filename)

    def export_readout_record(self, record, record_index, filename):
        """Exporte une fiche déjà lue, sans relire la station."""
        try:
            export_readout_punches_csv(
                [record], filename, start_index=record_index)
        except Exception as exc:
            self.errorOccurred.emit(
                "export de la fiche impossible : %s" % exc)
            return
        self.readoutRecordExported.emit(filename, record.punch_count)
        self.statusMessage.emit("Fiche exportée : %s" % filename)

    def erase_memory(self):
        self._dispatch(self._eraseMemoryRequested)

    def read_card(self):
        self._worker.reset_cancel()
        self._dispatch(self._readCardRequested)

    def cancel_card_read(self):
        self._worker.request_cancel()

    def set_debug(self, enabled):
        # Le journal n'est pas une opération série : pas d'état occupé.
        self._debugRequested.emit(bool(enabled))

    def shutdown(self):
        if not self._thread.isRunning():
            return
        self._worker.request_cancel()
        QMetaObject.invokeMethod(
            self._worker, "shutdown", Qt.ConnectionType.BlockingQueuedConnection)
        self._thread.quit()
        self._thread.wait(5000)

    # -- slots internes ------------------------------------------------------
    @Slot(str, int)
    def _on_connected(self, port, baud):
        self._connected = True
        self._port = port
        self._baud = baud
        self.connectedChanged.emit(True)
        self.connectionInfoChanged.emit(port, baud)

    @Slot()
    def _on_disconnected(self):
        self._connected = False
        self._port = ""
        self._baud = None
        self._config = {}
        self._records = []
        self._readout_records = []
        self.connectedChanged.emit(False)
        self.configChanged.emit({})
        self.memoryChanged.emit([])
        self.readoutMemoryChanged.emit([])

    @Slot(dict)
    def _on_config_ready(self, config):
        self._config = dict(config)
        self.configChanged.emit(dict(self._config))

    @Slot(list)
    def _on_memory_ready(self, records):
        self._records = list(records)
        self.memoryChanged.emit(list(self._records))

    @Slot(list)
    def _on_readout_ready(self, records):
        self._readout_records = list(records)
        self.readoutMemoryChanged.emit(list(self._readout_records))
