# -*- coding: utf-8 -*-
"""
pysiconfig/protocol.py — protocole et ligne de commande de pySiConfig.

Ce module contient le protocole et les commandes utilisées par le script
``pySiConfig.py``. Sans argument, ce script ouvre l'interface graphique ; avec
des arguments, il reste en ligne de commande.

Usage :
    python3 pySiConfig.py                          # interface graphique
    python3 pySiConfig.py --etat                   # etat de la station
    python3 pySiConfig.py --mode lecture           # mode Lecture (readout)
    python3 pySiConfig.py --mode poste             # mode Poste (control), code inchange
    python3 pySiConfig.py --poste 31               # poste fixe : mode Poste + code 31
    python3 pySiConfig.py --mode arrivee --code 100  # arrivee avec le code 100
    python3 pySiConfig.py --mode vidange           # mode Vidange (clear)
    python3 pySiConfig.py --code 31                # change seulement le code du poste
    python3 pySiConfig.py --regler-heure           # regle l'heure sur celle du PC
    python3 pySiConfig.py --export-memoire [fichier.csv]
    python3 pySiConfig.py --export-detail [fichier.csv]
    python3 pySiConfig.py --effacer-memoire
    python3 pySiConfig.py --vitesse 38400          # regle la vitesse de liaison
    python3 pySiConfig.py --port COM4              # force le port
    python3 pySiConfig.py --liste-ports            # liste les ports serie disponibles

Prerequis :  python3 -m pip install -r requirements.txt

Protocole SPORTident "etendu" (STX cmd len data CRC16 ETX), d'apres la
documentation constructeur et l'implementation de reference python-sireader
(G. Steinlin / S. Harston, GPLv3). Le code du poste occupe les 8 bits de
0x72 et les 2 bits de poids fort de 0x73 (bits 6-7), soit 1 a 1023.
"""

import argparse
import csv
import datetime
import time

from .models.readout_backup import (
    export_readout_csv,
    export_readout_punches_csv,
    parse_readout_backup,
)

try:
    import serial
    from serial.tools import list_ports
except ImportError:          # verifie plus bas, dans main()
    serial = None
    list_ports = None

MSG_PYSERIAL = ("Le module 'pyserial' est manquant.\n"
                "Installez-le avec :  pip install pyserial\n"
                "(ou :  python3 -m pip install --user pyserial)")

# --- Caracteres de protocole -------------------------------------------------
STX = 0x02
ETX = 0x03
NAK = 0x15
WAKEUP = 0xFF

# --- Commandes (protocole etendu) -------------------------------------------
C_SET_MS = 0xF0          # passage en mode "direct" (Master)
C_GET_BACKUP = 0x81      # lecture de la memoire de sauvegarde
C_GET_SYS_VAL = 0x83     # lecture des donnees systeme
C_SET_SYS_VAL = 0x82     # ecriture des donnees systeme
C_ERASE_BACKUP = 0xF5    # effacement de la memoire de sauvegarde
C_GET_TIME = 0xF7        # lecture de l'heure interne
C_SET_TIME = 0xF6        # reglage de l'heure interne
C_SET_BAUD = 0xFE        # reglage de la vitesse de liaison
C_BEEP = 0xF9
P_MS_DIRECT = 0x4D       # 'M'

# --- Vitesses de liaison supportees -----------------------------------------
STATION_BAUDS = {4800: 0x00, 38400: 0x01}

# --- Adresses dans les donnees systeme --------------------------------------
O_SERIAL_NO = 0x00       # 4 octets
O_FIRMWARE = 0x05        # 3 octets
O_MODEL_ID = 0x0B        # 2 octets
O_MEM_SIZE = 0x0D        # 1 octet, taille memoire en Ko
O_BACKUP_PTR_HI = 0x1C   # 2 octets, pointeur memoire (partie haute)
O_BACKUP_PTR_LO = 0x21   # 2 octets, pointeur memoire (partie basse)
O_MEM_OVERFLOW = 0x3D    # 1 octet, debordement memoire si != 0
O_PROGRAM = 0x70         # 1 octet  (bit 5 : 0 = competition, 1 = entrainement)
O_MODE = 0x71            # 1 octet  <-- le mode de la station
O_STATION_CODE = 0x72    # 2 octets : code bas + feedback/2 bits de code haut
O_FEEDBACK = 0x73        # 1 octet  : retour optique/sonore + 2 bits de code
O_PROTO = 0x74           # 1 octet  (configuration du protocole)

# --- Modes de station --------------------------------------------------------
MODES = {
    0x01: "Reglages speciaux SIAC (Air+)",
    0x02: "Poste de controle (Control)",
    0x03: "Depart (Start)",
    0x04: "Arrivee (Finish)",
    0x05: "Lecture (Readout)",
    0x06: "Vidange ancienne version (Clear)",
    0x07: "Vidange (Clear)",
    0x0A: "Verification (Check)",
    0x0B: "Imprimante (Printout)",
    0x0C: "Depart a declencheur (Sprinter)",
    0x0D: "Arrivee a declencheur (Sprinter)",
    0x12: "Poste balise Air+ (Beacon Control)",
    0x13: "Depart balise Air+ (Beacon Start)",
    0x14: "Arrivee balise Air+ (Beacon Finish)",
    0x15: "Lecture balise Air+ (Beacon Readout)",
}

# Noms acceptes en ligne de commande -> valeur du mode
MODE_NAMES = {
    "lecture": 0x05, "readout": 0x05, "dechargement": 0x05,
    "arrivee": 0x04, "finish": 0x04,
    "depart": 0x03, "start": 0x03,
    "poste": 0x02, "control": 0x02, "controle": 0x02,
    "vidange": 0x07, "clear": 0x07, "vider": 0x07,
    "verification": 0x0A, "check": 0x0A,
}

# En mode Lecture, la memoire de sauvegarde ne contient pas des poincons
# mais des fiches de lecture de puces (une par carte lue).
MODE_READOUT = 0x05
MODE_BC_READOUT = 0x15
READOUT_MODES = frozenset({MODE_READOUT, MODE_BC_READOUT})


def is_readout_mode(mode):
    """Vrai si le mode est un mode de lecture de puces."""
    return mode in READOUT_MODES


MODELS = {
    0x6F21: "SRR-dongle (SIMSRR1-AP)",
    0x8003: "BSF3", 0x8004: "BSF4",
    0x8084: "BSM4-RS232", 0x8086: "BSM6-RS232 / BSM6-USB",
    0x8115: "BSF5", 0x8117: "BSF7", 0x8118: "BSF8",
    0x8146: "BSF6", 0x8187: "BS7-SI-Master", 0x8188: "BS8-SI-Master",
    0x8197: "BSF7", 0x8198: "BSF8",
    0x9197: "BSM7-RS232 / BSM7-USB", 0x9198: "BSM8-USB / BSM8-SRR",
    0x9597: "BS7-S (Sprinter)", 0x9D9A: "BS11-BL (Air+)",
    0xB197: "BS7-P (imprimante)", 0xB198: "BS8-P (imprimante)",
    0xB897: "BS7-GSM", 0xCD9B: "BS11-BS (Air+)",
}


class SiError(Exception):
    pass


def si_crc(data: bytes) -> bytes:
    """CRC16 SPORTident (polynome 0x8005), tel que decrit dans la doc
    constructeur. Porte a l'identique depuis l'implementation de reference."""
    POLY, BITF = 0x8005, 0x8000
    if len(data) < 1:
        return b"\x00\x00"
    crc = data[0] if len(data) == 1 else int.from_bytes(data[0:2], "big")
    rest = data[2:]
    if rest:
        rest = rest + (b"\x00\x00" if len(rest) % 2 == 0 else b"\x00")
        for i in range(0, len(rest), 2):
            val = int.from_bytes(rest[i:i + 2], "big")
            for _ in range(16):
                if crc & BITF:
                    crc = ((crc << 1) & 0xFFFF)
                    if val & BITF:
                        crc += 1
                    crc ^= POLY
                else:
                    crc = ((crc << 1) & 0xFFFF)
                    if val & BITF:
                        crc += 1
                val = (val << 1) & 0xFFFF
    crc &= 0xFFFF
    return bytes([crc >> 8, crc & 0xFF])


def decode_card_number(raw3: bytes) -> int:
    """Decode le numero de puce stocke sur 3 octets dans la memoire."""
    number = int.from_bytes(raw3, "big")
    if number < 500000:
        low = int.from_bytes(raw3[1:3], "big")
        return low + (raw3[0] * 100000 if raw3[0] >= 2 else 0)
    return number


def decode_backup_record(raw: bytes):
    """Decode un enregistrement de 8 octets de la memoire station.

    Format : puce (3 octets), annee/mois (1), mois/jour/apres-midi (1),
    secondes (2), fraction de seconde (1)."""
    card = decode_card_number(raw[0:3])
    year = 2000 + (raw[3] >> 2)
    month = ((raw[3] & 0x03) << 2) | (raw[4] >> 6)
    day = (raw[4] & 0x3F) >> 1
    am_pm = raw[4] & 0x01
    error = ""
    when = None

    if raw[5] >= 0xF0:
        error = "Err%X" % (raw[5] & 0x0F)
    else:
        if month == 0:
            month = 12
            year -= 1
            error = "ErrDate"
        elif month > 12:
            month -= 12
            year += 1
            error = "ErrDate"

        seconds = int.from_bytes(raw[5:7], "big") + 12 * 3600 * am_pm
        microsecond = min(999999, int(round(raw[7] / 256.0 * 1000000)))
        try:
            when = (datetime.datetime(year, month, day)
                    + datetime.timedelta(seconds=seconds,
                                         microseconds=microsecond))
        except ValueError:
            when = None
            if not error:
                error = "ErrDate"

    return {"card": card, "time": when, "error": error}


def default_export_filename(cfg):
    serial_no = cfg.get("serial") or "inconnu"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return "memoire-station-%s-%s.csv" % (serial_no, stamp)


def default_readout_filename(cfg):
    serial_no = cfg.get("serial") or "inconnu"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return "fiches-lecture-%s-%s.csv" % (serial_no, stamp)


def default_readout_detail_filename(cfg):
    serial_no = cfg.get("serial") or "inconnu"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return "fiches-lecture-detail-%s-%s.csv" % (serial_no, stamp)


def export_backup_csv(records, filename):
    """Ecrit les enregistrements dans un CSV lisible par un tableur.

    La memoire de la station ne stocke pas le code du poste dans chaque
    enregistrement : on exporte donc uniquement la puce, l'horodatage et
    l'eventuelle erreur."""
    with open(filename, "w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["puce", "date", "heure", "erreur"])
        for record in records:
            when = record["time"]
            if when is not None:
                date_txt = when.strftime("%Y-%m-%d")
                time_txt = when.strftime("%H:%M:%S.") + "%03d" % (
                    when.microsecond // 1000)
            else:
                date_txt = ""
                time_txt = ""
            writer.writerow([record["card"], date_txt, time_txt,
                             record["error"]])
    return filename


class SiStation:
    def __init__(self, port, verbose=False):
        self.verbose = verbose
        self.baudrate = None
        self.station_code = None
        self.serial = serial.Serial(port, baudrate=38400, timeout=2)
        self.port = port

    def close(self):
        try:
            self.serial.close()
        except Exception:
            pass

    # -- bas niveau ----------------------------------------------------------
    def _send(self, command, params=b""):
        self.serial.reset_input_buffer()
        body = bytes([command, len(params)]) + params
        frame = bytes([STX]) + body + si_crc(body) + bytes([ETX])
        if self.verbose:
            print("  >>", frame.hex(" "))
        # En mode Poste, la station se remet en veille entre deux commandes :
        # quelques octets 0xFF la reveillent avant la trame.
        self.serial.write(bytes([WAKEUP]) * 8 + frame)
        self.serial.flush()
        return self._read()

    def _read(self):
        # On saute les eventuels octets de reveil (0xFF) avant le STX.
        deadline = time.time() + 3
        while True:
            b = self.serial.read(1)
            if not b:
                raise SiError("pas de reponse de la station")
            if b[0] == STX:
                break
            if b[0] == NAK:
                raise SiError("commande refusee par la station (NAK)")
            if b[0] != WAKEUP and time.time() > deadline:
                raise SiError("reponse illisible (octet 0x%02X)" % b[0])
        cmd = self.serial.read(1)
        length = self.serial.read(1)
        if not cmd or not length:
            raise SiError("reponse tronquee")
        payload = self.serial.read(length[0])
        crc = self.serial.read(2)
        etx = self.serial.read(1)
        if len(payload) != length[0] or len(crc) != 2 or not etx:
            raise SiError("reponse tronquee")
        if etx[0] != ETX:
            raise SiError("octet de fin ETX manquant")
        if si_crc(cmd + length + payload) != crc:
            raise SiError("CRC invalide")
        if self.verbose:
            print("  <<", (bytes([STX]) + cmd + length + payload + crc + etx).hex(" "))
        self.station_code = int.from_bytes(payload[0:2], "big")
        return cmd[0], payload[2:]

    def handshake(self):
        """Etablit le dialogue : essai a 38400 bauds puis a 4800 bauds."""
        for baud in (38400, 4800):
            self.serial.baudrate = baud
            self.serial.reset_input_buffer()
            try:
                self._send(C_SET_MS, bytes([P_MS_DIRECT]))
                self.baudrate = baud
                return baud
            except SiError:
                continue
        raise SiError("aucune station SPORTident BSM7/BSM8 ne repond sur ce port")

    # -- heure ---------------------------------------------------------------
    def get_time(self):
        """Lit l'heure interne de la station (commande 0xF7)."""
        _cmd, data = self._send(C_GET_TIME)
        if len(data) < 7:
            raise SiError("reponse inattendue a la lecture de l'heure")
        year = 2000 + data[0]
        month, day = data[1], data[2]
        am_pm = data[3] & 0x01
        seconds = int.from_bytes(data[4:6], "big")
        hour = am_pm * 12 + seconds // 3600
        minute = (seconds % 3600) // 60
        second = seconds % 60
        microsecond = min(999999, int(round(data[6] / 256.0 * 1000000)))
        return datetime.datetime(year, month, day, hour, minute, second, microsecond)

    def set_time(self, when=None):
        """Regle l'heure interne de la station (commande 0xF6).

        'when' est un datetime local ; par defaut l'heure du PC. La station
        ne stocke pas de fuseau horaire : elle affiche l'heure locale au
        moment du reglage, sans gestion automatique de l'heure d'ete."""
        when = when or datetime.datetime.now()
        seconds = (when.hour % 12) * 3600 + when.minute * 60 + when.second
        fraction = min(255, int(round(when.microsecond / 1000000.0 * 256)))
        payload = bytes([
            when.year % 100,
            when.month,
            when.day,
            ((when.isoweekday() % 7) << 1) | (when.hour // 12),
        ]) + seconds.to_bytes(2, "big") + bytes([fraction])
        self._send(C_SET_TIME, payload)

    def set_baud(self, baud):
        """Regle la vitesse de liaison de la station (commande 0xFE).

        La station bascule immediatement ; il faut ensuite rouvrir le port
        serie a la nouvelle vitesse pour poursuivre le dialogue."""
        if baud not in STATION_BAUDS:
            raise SiError("vitesse non supportee : %s bauds" % baud)
        self._send(C_SET_BAUD, bytes([STATION_BAUDS[baud]]))

    # -- donnees systeme -----------------------------------------------------
    def get_sys(self, offset, length):
        cmd, data = self._send(C_GET_SYS_VAL, bytes([offset, length]))
        if not data or data[0] != offset:
            raise SiError("reponse inattendue a la lecture de 0x%02X" % offset)
        return data[1:1 + length]

    def set_sys(self, offset, value: bytes):
        self._send(C_SET_SYS_VAL, bytes([offset]) + value)

    def beep(self, count=1):
        try:
            self._send(C_BEEP, bytes([count]))
        except SiError:
            pass

    def read_config(self):
        cfg = {}
        cfg["mode"] = self.get_sys(O_MODE, 1)[0]

        # Code du poste : 8 bits dans 0x72, 2 bits hauts dans 0x73 (6-7).
        code_raw = self.get_sys(O_STATION_CODE, 2)
        cfg["code"] = code_raw[0] | (((code_raw[1] & 0xC0) >> 6) << 8)
        cfg["feedback_raw"] = code_raw[1]
        cfg["optical"] = bool(code_raw[1] & 0x01)
        cfg["audible"] = bool(code_raw[1] & 0x04)

        proto = self.get_sys(O_PROTO, 1)[0]
        cfg["proto_raw"] = proto
        cfg["ext_proto"] = bool(proto & 0x01)
        cfg["auto_send"] = bool(proto & 0x02)
        cfg["handshake"] = bool(proto & 0x04)
        cfg["pw_access"] = bool(proto & 0x10)
        cfg["punch_read"] = bool(proto & 0x80)
        try:
            cfg["model"] = int.from_bytes(self.get_sys(O_MODEL_ID, 2), "big")
        except SiError:
            cfg["model"] = None
        try:
            raw = self.get_sys(O_SERIAL_NO, 4)
            cfg["serial"] = int.from_bytes(raw, "big")
        except SiError:
            cfg["serial"] = None
        try:
            fw = self.get_sys(O_FIRMWARE, 3)
            cfg["firmware"] = fw.decode("ascii", "replace")
        except SiError:
            cfg["firmware"] = None
        try:
            cfg["time"] = self.get_time()
        except (SiError, ValueError):
            cfg["time"] = None

        try:
            cfg["mem_kb"] = self.get_sys(O_MEM_SIZE, 1)[0]
        except SiError:
            cfg["mem_kb"] = None
        try:
            hi = self.get_sys(O_BACKUP_PTR_HI, 2)
            lo = self.get_sys(O_BACKUP_PTR_LO, 2)
            cfg["backup_end"] = int.from_bytes(hi + lo, "big")
        except SiError:
            cfg["backup_end"] = None
        try:
            cfg["mem_overflow"] = self.get_sys(O_MEM_OVERFLOW, 1)[0] != 0
        except SiError:
            cfg["mem_overflow"] = None
        if cfg["backup_end"] is None:
            cfg["backup_count"] = None
        else:
            cfg["backup_count"] = max(0, (cfg["backup_end"] - 0x100) // 8)
        return cfg

    def set_mode(self, mode):
        """Ecrit le mode, et pour le mode Lecture ajuste aussi le protocole
        (protocole etendu + handshake, envoi automatique desactive) qui est la
        configuration attendue par les logiciels de lecture de puces."""
        self.set_sys(O_MODE, bytes([mode]))
        if mode == 0x05:
            proto = self.get_sys(O_PROTO, 1)[0]
            new = (proto & 0x10) | 0x01 | 0x04   # garde "mot de passe", ext+handshake
            if new != proto:
                self.set_sys(O_PROTO, bytes([new]))

    def set_code(self, code):
        """Regle le code du poste (1-1023).

        Le code occupe 0x72 (8 bits bas) et les bits 6-7 de 0x73
        (2 bits hauts). Les bits de retour optique/sonore de 0x73 sont
        preserves."""
        if not 1 <= code <= 1023:
            raise SiError("code de poste invalide : %d (valeurs 1 a 1023)" % code)
        feedback = self.get_sys(O_FEEDBACK, 1)[0]
        high = (feedback & 0x3F) | (((code >> 8) & 0x03) << 6)
        self.set_sys(O_STATION_CODE, bytes([code & 0xFF, high]))

    # -- memoire de sauvegarde ----------------------------------------------
    def read_backup_raw(self):
        """Lit la memoire de sauvegarde brute (commande 0x81).

        La lecture commence toujours a 0x100 et s'arrete au pointeur stocke
        dans les donnees systeme. Le contenu depend du mode : poincons de
        8 octets dans les modes de controle, fiches de lecture en mode
        Lecture."""
        hi = self.get_sys(O_BACKUP_PTR_HI, 2)
        lo = self.get_sys(O_BACKUP_PTR_LO, 2)
        end_ptr = int.from_bytes(hi + lo, "big")
        if end_ptr <= 0x100:
            return b""

        memory = bytearray()
        ptr = 0x100
        while ptr < end_ptr:
            count = min(0x80, end_ptr - ptr)
            _cmd, data = self._send(C_GET_BACKUP,
                                    ptr.to_bytes(3, "big") + bytes([count]))
            expected = ptr.to_bytes(3, "big")
            if len(data) < 3 + count or data[:3] != expected:
                raise SiError("reponse inattendue a la lecture de la memoire "
                              "(0x%06X)" % ptr)
            memory.extend(data[3:3 + count])
            ptr += count
        return bytes(memory)

    def read_backup(self):
        """Lit toute la memoire de sauvegarde et decode les poincons.

        Retourne une liste de dicts {'card', 'time', 'error'}. Cette methode
        ne s'applique qu'aux modes de controle ; en mode Lecture, utiliser
        :meth:`read_backup_raw` et le decodeur de fiches de lecture."""
        memory = self.read_backup_raw()
        records = []
        for offset in range(0, len(memory) - (len(memory) % 8), 8):
            records.append(decode_backup_record(memory[offset:offset + 8]))
        return records

    def erase_backup(self):
        """Efface la memoire de sauvegarde (commande 0xF5)."""
        self._send(C_ERASE_BACKUP)


def describe(cfg, port, baud):
    model = MODELS.get(cfg["model"], None)
    lines = []
    lines.append("Port serie ............ %s (%d bauds)" % (port, baud))
    if cfg["model"] is not None:
        lines.append("Modele ................ %s (0x%04X)"
                     % (model or "inconnu", cfg["model"]))
    if cfg["serial"]:
        lines.append("Numero de serie ....... %d" % cfg["serial"])
    if cfg["firmware"]:
        lines.append("Firmware .............. %s" % cfg["firmware"])
    if cfg.get("time"):
        lines.append("Heure station ......... %s"
                     % cfg["time"].strftime("%Y-%m-%d %H:%M:%S"))
        delta = (cfg["time"] - datetime.datetime.now()).total_seconds()
        lines.append("Ecart avec le PC ...... %+d s" % round(delta))
    lines.append("MODE ACTUEL ........... %s  (0x%02X)"
                 % (MODES.get(cfg["mode"], "inconnu"), cfg["mode"]))
    lines.append("Code du poste ......... %d" % cfg["code"])
    lines.append("  (reglage actuel ; non stocke dans chaque poincon)")
    if cfg["code"] > 255:
        lines.append("  (code > 255 : non stocke par les puces SI5)")
    lines.append("Retour de poincon ..... optique:%s  sonore:%s"
                 % ("oui" if cfg.get("optical") else "non",
                    "oui" if cfg.get("audible") else "non"))
    if cfg.get("backup_count") is not None:
        count = cfg["backup_count"]
        end_ptr = cfg.get("backup_end") or 0x100
        if is_readout_mode(cfg.get("mode")):
            used = max(0, end_ptr - 0x100)
            if cfg.get("mem_kb"):
                capacity = max(0, (cfg["mem_kb"] * 1024 - 0x100) // 8)
                percent = (100.0 * count / capacity) if capacity else 0.0
                lines.append(
                    "Memoire lecture ....... %d unites de 8 octets / %d (%.1f %%)"
                    % (count, capacity, percent))
            else:
                lines.append(
                    "Memoire lecture ....... %d unites de 8 octets (%d octets)"
                    % (count, used))
            lines.append("  (%d octets utilises · fiches de lecture de puces, "
                         "pas des poincons)" % used)
        elif cfg.get("mem_kb"):
            capacity = max(0, (cfg["mem_kb"] * 1024 - 0x100) // 8)
            percent = (100.0 * count / capacity) if capacity else 0.0
            lines.append("Memoire station ....... %d poincons / %d (%.1f %%)"
                         % (count, capacity, percent))
        else:
            lines.append("Memoire station ....... %d poincons" % count)
        lines.append("Pointeur memoire ...... 0x%04X" % end_ptr)
        lines.append("Debordement memoire ... %s"
                     % ("OUI" if cfg.get("mem_overflow") else "non"))
    lines.append("Protocole (0x74=0x%02X)  protocole etendu:%s  envoi auto:%s  handshake:%s"
                 % (cfg["proto_raw"],
                    "oui" if cfg["ext_proto"] else "non",
                    "oui" if cfg["auto_send"] else "non",
                    "oui" if cfg["handshake"] else "non"))
    return "\n".join(lines)


def candidate_ports():
    ports = []
    for p in list_ports.comports():
        ports.append(p.device)
    # Les adaptateurs USB-serie en premier (FTDI, Prolific, CP210x...)
    def score(dev):
        d = dev.lower()
        for i, key in enumerate(("usbserial", "usbmodem", "ttyusb", "ttyacm", "com")):
            if key in d:
                return i
        return 9
    return sorted(ports, key=score)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="pySiConfig",
        description="Lire et configurer une station SPORTident BSM7-BSM8.")
    ap.add_argument("--port", help="port serie (ex: COM4, /dev/tty.usbserial-A1)")
    ap.add_argument("--etat", "--status", dest="status", action="store_true",
                    help="afficher l'etat de la station (mode ligne de commande)")
    ap.add_argument("--mode", help="nouveau mode : " + ", ".join(sorted(set(MODE_NAMES))))
    ap.add_argument("--code", type=int, metavar="N",
                    help="code du poste (1-1023)")
    ap.add_argument("--poste", type=int, metavar="N",
                    help="configurer un poste de controle fixe avec le code N (1-1023)")
    ap.add_argument("--regler-heure", dest="set_time", action="store_true",
                    help="regler l'heure de la station sur celle du PC")
    ap.add_argument("--export-memoire", nargs="?", const=True, metavar="FICHIER",
                    help="exporter la memoire en CSV (poincons ou fiches de "
                         "lecture selon le mode)")
    ap.add_argument("--export-detail", nargs="?", const=True, metavar="FICHIER",
                    help="exporter le detail des poincons des fiches de "
                         "lecture (mode Lecture uniquement)")
    ap.add_argument("--effacer-memoire", action="store_true",
                    help="effacer la memoire de la station (irreversible)")
    ap.add_argument("--vitesse", choices=("4800", "38400"),
                    help="regler la vitesse de liaison de la station (bauds)")
    ap.add_argument("--oui", "--yes", dest="yes", action="store_true",
                    help="ne pas demander de confirmation")
    ap.add_argument("--liste-ports", dest="list_only", action="store_true",
                    help="lister les ports serie et quitter")
    ap.add_argument("--debug", action="store_true", help="afficher les trames")
    args = ap.parse_args(argv)

    if serial is None:
        print(MSG_PYSERIAL)
        return 1

    if args.list_only:
        print("Ports serie detectes :")
        for p in list_ports.comports():
            print("  %-28s %s" % (p.device, p.description))
        return 0

    for label, value in (("--code", args.code), ("--poste", args.poste)):
        if value is not None and not 1 <= value <= 1023:
            print("%s : code invalide %d (valeurs 1 a 1023)." % (label, value))
            return 2
    if (args.poste is not None and args.code is not None
            and args.poste != args.code):
        print("--poste et --code indiquent des codes differents.")
        return 2

    target_mode = None
    if args.mode:
        key = (args.mode.lower().replace("é", "e").replace("ô", "o")
               .replace("è", "e").strip())
        if key not in MODE_NAMES:
            print("Mode inconnu : %s" % args.mode)
            print("Modes possibles : %s" % ", ".join(sorted(set(MODE_NAMES))))
            return 2
        target_mode = MODE_NAMES[key]

    target_code = args.code
    if args.poste is not None:
        if target_mode is not None and target_mode != 0x02:
            print("--poste implique le mode Poste (control) ; "
                  "--mode %s est incompatible." % args.mode)
            return 2
        target_mode = 0x02
        target_code = args.poste

    ports = [args.port] if args.port else candidate_ports()
    if not ports:
        print("Aucun port serie detecte. Branchez la station (et son adaptateur "
              "USB-serie) puis reessayez.")
        return 1

    station = None
    errors = []
    for port in ports:
        try:
            st = SiStation(port, verbose=args.debug)
        except Exception as exc:
            errors.append("%s : %s" % (port, exc))
            continue
        try:
            baud = st.handshake()
            station = st
            break
        except SiError as exc:
            errors.append("%s : %s" % (port, exc))
            st.close()

    if station is None:
        print("Station introuvable.")
        for e in errors:
            print("  - %s" % e)
        print("\nVerifiez : station reliee au PC, pilote USB-serie installe, "
              "aucun autre logiciel (SI Config, OE...) connecte au port.")
        return 1

    try:
        requested_baud = int(args.vitesse) if args.vitesse else None
        if requested_baud is not None:
            if requested_baud == station.baudrate:
                print("Vitesse de liaison : deja %d bauds." % requested_baud)
            else:
                print("Vitesse de liaison : %d -> %d bauds."
                      % (station.baudrate, requested_baud))
                if not args.yes:
                    rep = input("Confirmer ? [o/N] ").strip().lower()
                    if rep not in ("o", "oui", "y", "yes"):
                        print("Annule, rien n'a ete modifie.")
                        return 0
                old_port = station.port
                station.set_baud(requested_baud)
                time.sleep(0.3)
                station.close()
                station = SiStation(old_port, verbose=args.debug)
                try:
                    baud = station.handshake()
                except SiError as exc:
                    print("Echec de la reconnexion a %d bauds : %s"
                          % (requested_baud, exc))
                    return 1
                if baud != requested_baud:
                    print("Echec : la station repond a %d bauds au lieu de %d."
                          % (baud, requested_baud))
                    return 1
                print("OK — liaison etablie a %d bauds." % baud)
            print()

        cfg = station.read_config()
        print()
        print(describe(cfg, station.port, station.baudrate))
        print()

        has_request = any([
            args.set_time,
            target_code is not None,
            target_mode is not None,
            args.export_memoire is not None,
            args.export_detail is not None,
            args.effacer_memoire,
        ])

        if not has_request:
            if not is_readout_mode(cfg["mode"]):
                print("La station n'est pas en mode Lecture. Pour la programmer :")
                print("    python3 pySiConfig.py --mode lecture")
            else:
                print("La station est deja en mode Lecture : rien a faire.")
            if (cfg.get("time") is not None
                    and abs((cfg["time"] - datetime.datetime.now()).total_seconds()) > 2):
                print()
                print("L'heure de la station derive. Pour la regler sur celle du PC :")
                print("    python3 pySiConfig.py --regler-heure")
            print()
            print("Pour configurer un poste de controle fixe :")
            print("    python3 pySiConfig.py --poste 31")
            if is_readout_mode(cfg["mode"]):
                print("En mode Lecture, la memoire contient des fiches de lecture")
                print("de puces. Pour les exporter : --export-memoire")
                print("Pour le detail par poincon : --export-detail")
                print("Pour les effacer : --effacer-memoire "
                      "(confirmation EFFACER).")
            else:
                print("Pour exporter ou effacer la memoire : "
                      "--export-memoire / --effacer-memoire")
            return 0

        changes = []
        now = datetime.datetime.now()
        if args.set_time:
            current = (cfg["time"].strftime("%Y-%m-%d %H:%M:%S")
                       if cfg.get("time") else "illisible")
            changes.append("Heure : %s -> %s"
                           % (current, now.strftime("%Y-%m-%d %H:%M:%S")))
        if target_code is not None and target_code != cfg["code"]:
            changes.append("Code du poste : %d -> %d" % (cfg["code"], target_code))
        if target_mode is not None and target_mode != cfg["mode"]:
            changes.append("Mode : %s -> %s"
                           % (MODES.get(cfg["mode"], "inconnu"),
                              MODES.get(target_mode, "0x%02X" % target_mode)))

        if target_code is not None and target_code > 255:
            print("Attention : un code superieur a 255 n'est pas stocke par "
                  "les puces SI5.")
            print()

        if changes:
            print("Changements demandes :")
            for change in changes:
                print("  - %s" % change)
            if not args.yes:
                rep = input("Confirmer ? [o/N] ").strip().lower()
                if rep not in ("o", "oui", "y", "yes"):
                    print("Annule, rien n'a ete modifie.")
                    return 0

            if args.set_time:
                now = datetime.datetime.now()
                print("Reglage de l'heure sur %s..."
                      % now.strftime("%Y-%m-%d %H:%M:%S"))
                station.set_time(now)
                time.sleep(0.2)
                actual = station.read_config().get("time")
                if actual is None:
                    print("Echec : impossible de relire l'heure de la station.")
                    return 1
                delta = (actual - datetime.datetime.now()).total_seconds()
                if abs(delta) > 2:
                    print("Echec : la station annonce %s (ecart %+d s)."
                          % (actual.strftime("%Y-%m-%d %H:%M:%S"), round(delta)))
                    return 1
                print("OK — heure reglee : %s"
                      % actual.strftime("%Y-%m-%d %H:%M:%S"))

            if target_code is not None and target_code != cfg["code"]:
                print("Reglage du code du poste sur %d..." % target_code)
                station.set_code(target_code)
                time.sleep(0.2)
                actual_code = station.read_config()["code"]
                if actual_code != target_code:
                    print("Echec : la station annonce le code %d." % actual_code)
                    return 1
                print("OK — code du poste : %d" % actual_code)

            if target_mode is not None and target_mode != cfg["mode"]:
                print("Changement de mode : %s -> %s..."
                      % (MODES.get(cfg["mode"], "inconnu"),
                         MODES.get(target_mode, "0x%02X" % target_mode)))
                station.set_mode(target_mode)
                time.sleep(0.2)
                actual_mode = station.read_config()["mode"]
                if actual_mode != target_mode:
                    print("Echec : la station annonce le mode %s (0x%02X)."
                          % (MODES.get(actual_mode, "inconnu"), actual_mode))
                    return 1
                print("OK — mode : %s"
                      % MODES.get(actual_mode, "0x%02X" % actual_mode))

            station.beep(1)
            cfg = station.read_config()
            print()
            print(describe(cfg, station.port, station.baudrate))
            print()
        else:
            if target_code is not None:
                print("Le code du poste est deja %d : rien a changer." % target_code)
            if target_mode is not None:
                print("La station est deja en mode %s : rien a changer."
                      % MODES.get(target_mode, "0x%02X" % target_mode))
            if args.set_time:
                print("L'heure de la station est deja a l'heure du PC.")
            print()

        if (args.export_memoire is not None
                or args.export_detail is not None):
            cfg = station.read_config()
            count = cfg.get("backup_count")
            if count is None:
                print("Echec : impossible de lire la taille de la memoire.")
                return 1
            if is_readout_mode(cfg.get("mode")):
                print("Lecture des fiches de lecture (mode Lecture)...")
                try:
                    readouts = parse_readout_backup(station.read_backup_raw())
                except SiError as exc:
                    print("Echec de la lecture de la memoire : %s" % exc)
                    return 1
                if args.export_memoire is not None:
                    filename = (args.export_memoire
                                if isinstance(args.export_memoire, str)
                                else default_readout_filename(cfg))
                    try:
                        export_readout_csv(readouts, filename)
                    except OSError as exc:
                        print("Echec de l'ecriture de %s : %s" % (filename, exc))
                        return 1
                    print("OK — %d fiche(s) de lecture exportee(s) dans %s"
                          % (len(readouts), filename))
                    for record in readouts:
                        print("  - 0x%06X  %s"
                              % (record.address, record.label()))
                if args.export_detail is not None:
                    filename = (args.export_detail
                                if isinstance(args.export_detail, str)
                                else default_readout_detail_filename(cfg))
                    try:
                        export_readout_punches_csv(readouts, filename)
                    except OSError as exc:
                        print("Echec de l'ecriture de %s : %s" % (filename, exc))
                        return 1
                    punch_count = sum(record.punch_count
                                      for record in readouts)
                    print("OK — detail de %d fiche(s), %d poincon(s) "
                          "exporte(s) dans %s"
                          % (len(readouts), punch_count, filename))
                problem_count = sum(1 for record in readouts
                                    if record.problem_text())
                if problem_count:
                    print("  %d fiche(s) avec probleme." % problem_count)
                print()
            else:
                if args.export_detail is not None:
                    print("L'export detail n'est disponible qu'en mode "
                          "Lecture (0x05).")
                    return 1
                print("Lecture de la memoire de la station (%d poincons)..."
                      % count)
                records = station.read_backup()
                filename = (args.export_memoire
                            if isinstance(args.export_memoire, str)
                            else default_export_filename(cfg))
                try:
                    export_backup_csv(records, filename)
                except OSError as exc:
                    print("Echec de l'ecriture de %s : %s" % (filename, exc))
                    return 1
                print("OK — %d enregistrements exportes dans %s"
                      % (len(records), filename))
                valid = [r["time"] for r in records
                         if r["time"] is not None and not r["error"]]
                if valid:
                    print("  Periode : %s -> %s"
                          % (min(valid).strftime("%Y-%m-%d %H:%M:%S"),
                             max(valid).strftime("%Y-%m-%d %H:%M:%S")))
                error_count = sum(1 for r in records if r["error"])
                if error_count:
                    print("  %d enregistrement(s) avec erreur." % error_count)
                print()

        if args.effacer_memoire:
            cfg = station.read_config()
            count = cfg.get("backup_count")
            if count is None:
                print("Echec : impossible de lire l'etat de la memoire.")
                return 1
            readout = is_readout_mode(cfg.get("mode"))
            if count == 0:
                print("La memoire de la station est deja vide.")
            else:
                if readout:
                    print("La memoire contient %d unites de 8 octets "
                          "(fiches de lecture)." % count)
                    print("L'effacement supprimera definitivement ces fiches.")
                else:
                    print("La memoire contient %d poincons." % count)
                print("Cette operation est irreversible.")
                if not args.yes:
                    rep = input("Tapez EFFACER pour confirmer : ").strip()
                    if rep.upper() != "EFFACER":
                        print("Annule, memoire inchangee.")
                        return 0
                station.erase_backup()
                time.sleep(0.3)
                cfg2 = station.read_config()
                remaining = cfg2.get("backup_count")
                if remaining:
                    if readout:
                        print("Echec : la station annonce encore %d unites "
                              "de 8 octets." % remaining)
                    else:
                        print("Echec : la station annonce encore %d poincons."
                              % remaining)
                    return 1
                if remaining is None:
                    print("Echec : impossible de verifier la memoire apres "
                          "effacement.")
                    return 1
                station.beep(1)
                print("OK — memoire de la station effacee.")
                print()
                print(describe(cfg2, station.port, station.baudrate))
                print()

        return 0
    except SiError as exc:
        print("Erreur de communication : %s" % exc)
        return 1
    finally:
        station.close()
