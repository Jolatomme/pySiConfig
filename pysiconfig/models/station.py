# -*- coding: utf-8 -*-
"""Accès matériel à la station SPORTident.

Ce module réutilise le protocole de ``pysiconfig.protocol`` et ajoute une
variante de ``SiStation`` qui remonte les trames échangées à l'interface
graphique (journal de débogage).
"""

from __future__ import annotations

import time
from collections import deque

from ..protocol import (
    ETX,
    MODELS,
    MODES,
    MSG_PYSERIAL,
    NAK,
    O_PROTO,
    STX,
    WAKEUP,
    SiError,
    SiStation,
    candidate_ports,
    default_export_filename,
    default_readout_detail_filename,
    default_readout_filename,
    export_backup_csv,
    is_readout_mode,
    list_ports,
    serial,
    si_crc,
)

from .readout_backup import default_readout_record_filename

PYSERIAL_AVAILABLE = serial is not None and list_ports is not None

# --- Lecture des puces (protocole étendu) -----------------------------------
C_GET_SI5 = 0xB1
C_GET_SI6 = 0xE1
C_GET_SI9 = 0xEF
C_SI5_DET = 0xE5
C_SI6_DET = 0xE6
C_SI_REM = 0xE7
C_SI9_DET = 0xE8
C_TRANS_REC = 0xD3
ACK = 0x06

CARD_EVENTS = frozenset({C_SI5_DET, C_SI6_DET, C_SI_REM, C_SI9_DET})
UNSOLICITED = frozenset({C_TRANS_REC}) | CARD_EVENTS

# Blocs demandés par une station en mode 192 poinçons (0x33 = 0xFF).
O_SI6_BLOCKS = 0x33


class SiTimeout(SiError):
    """Délai expiré sans octet reçu de la station."""


def available_ports():
    """Retourne [(port, description), ...], adaptateurs USB en premier."""
    if not PYSERIAL_AVAILABLE:
        return []
    descriptions = {info.device: info.description for info in list_ports.comports()}
    ordered = candidate_ports()
    ports = [(device, descriptions.get(device, "")) for device in ordered]
    # candidate_ports() liste tous les ports, mais on reste défensif.
    known = {device for device, _ in ports}
    for device, description in descriptions.items():
        if device not in known:
            ports.append((device, description))
    return ports


class TracedSiStation(SiStation):
    """Variante de ``SiStation`` qui journalise les trames TX/RX.

    Le code bas niveau est repris de ``pysiconfig.protocol.SiStation`` ; seule
    la journalisation change. Les erreurs restent des ``SiError``.
    """

    def __init__(self, port, trace=None):
        self._trace_callback = trace
        self._events = deque()
        super().__init__(port, verbose=False)

    def _trace(self, direction, frame):
        if self._trace_callback is not None:
            self._trace_callback(direction, frame.hex(" ").upper())

    def _send(self, command, params=b""):
        self.serial.reset_input_buffer()
        body = bytes([command, len(params)]) + params
        frame = bytes([STX]) + body + si_crc(body) + bytes([ETX])
        self._trace("→", frame)
        # En mode Poste, la station se remet en veille entre deux commandes :
        # quelques octets 0xFF la réveillent avant la trame.
        self.serial.write(bytes([WAKEUP]) * 8 + frame)
        self.serial.flush()
        while True:
            reply_command, data = self._read()
            if reply_command == command:
                return reply_command, data
            if reply_command in UNSOLICITED:
                # Une puce peut être insérée ou retirée pendant une autre
                # commande. On garde l'événement pour la lecture de puce.
                self._events.append((reply_command, data))
                continue
            raise SiError(
                "réponse inattendue : commande 0x%02X au lieu de 0x%02X"
                % (reply_command, command))

    def _read(self):
        # On saute les éventuels octets de réveil (0xFF) avant le STX.
        deadline = time.time() + 3
        while True:
            octet = self.serial.read(1)
            if not octet:
                raise SiTimeout("pas de réponse de la station")
            if octet[0] == STX:
                break
            if octet[0] == NAK:
                raise SiError("commande refusée par la station (NAK)")
            if octet[0] != WAKEUP and time.time() > deadline:
                raise SiError("réponse illisible (octet 0x%02X)" % octet[0])

        command = self.serial.read(1)
        length = self.serial.read(1)
        if not command or not length:
            raise SiError("réponse tronquée")
        payload = self.serial.read(length[0])
        crc = self.serial.read(2)
        etx = self.serial.read(1)
        if len(payload) != length[0] or len(crc) != 2 or not etx:
            raise SiError("réponse tronquée")
        if etx[0] != ETX:
            raise SiError("octet de fin ETX manquant")

        frame = bytes([STX]) + command + length + payload + crc + etx
        self._trace("←", frame)

        if si_crc(command + length + payload) != crc:
            raise SiError("CRC invalide")
        self.station_code = int.from_bytes(payload[0:2], "big")
        return command[0], payload[2:]

    # -- lecture de puce -----------------------------------------------------
    def read_event(self):
        """Retourne la prochaine trame spontanée, ou ``None`` après 2 s."""
        if self._events:
            return self._events.popleft()
        try:
            return self._read()
        except SiTimeout:
            return None

    def ack_card(self):
        """Acquitte une lecture de puce : la station bipe et clignote."""
        self._trace("→", bytes([ACK]))
        self.serial.write(bytes([ACK]))
        self.serial.flush()

    def read_si5_image(self):
        """Lit l'image complète d'une SI5 (commande 0xB1)."""
        _command, data = self._send(C_GET_SI5)
        if len(data) < 128:
            raise SiError(
                "réponse SI5 trop courte (%d octets au lieu de 128)"
                % len(data))
        return bytes(data[:128])

    def read_card_block(self, command, block):
        """Lit un bloc de 128 octets (0xE1 pour SI6, 0xEF pour les autres)."""
        _reply, data = self._send(command, bytes([block]))
        if len(data) < 129:
            raise SiError(
                "bloc %d : réponse trop courte (%d octets)"
                % (block, len(data)))
        if data[0] != block:
            raise SiError(
                "bloc %d demandé, bloc %d reçu" % (block, data[0]))
        return bytes(data[1:129])

    def ensure_readout_mode(self):
        """Passe la station en mode Lecture et active le protocole attendu."""
        cfg = self.read_config()
        if not is_readout_mode(cfg.get("mode")):
            self.set_mode(0x05)
            time.sleep(0.2)
            cfg = self.read_config()
            if not is_readout_mode(cfg.get("mode")):
                raise SiError(
                    "la station n'a pas accepté le mode Lecture (0x%02X)"
                    % (cfg.get("mode") or 0))

        proto = cfg.get("proto_raw")
        if proto is not None:
            # Protocole étendu + handshake, envoi automatique désactivé.
            wanted = (proto & 0x10) | 0x01 | 0x04
            if wanted != proto:
                self.set_sys(O_PROTO, bytes([wanted]))
                time.sleep(0.1)
                cfg = self.read_config()
        return cfg

