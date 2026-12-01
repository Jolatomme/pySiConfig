# -*- coding: utf-8 -*-
"""Tests du mode Lecture (readout) de la station.

En mode Lecture, la mémoire de sauvegarde contient des fiches de lecture de
puces, et non des poinçons. L'export doit produire un CSV de fiches et
l'effacement doit rester possible avec confirmation.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pysiconfig.protocol import describe, is_readout_mode, main


def make_block(fill=0xEE):
    return bytearray([fill] * 128)


def modern_block(number, series, punches=0):
    block = make_block()
    block[4:8] = b"\xEA\xEA\xEA\xEA"
    block[0x16] = punches
    block[0x18] = series
    block[0x19:0x1C] = int(number).to_bytes(3, "big")
    return block


def make_si9_slot(number=1_999_026, punches=4):
    block0 = modern_block(number, 0x01, punches)
    block1 = make_block()
    return bytes(block0) + bytes(block1)


def make_siac_slot(number=8_533_506, punches=19):
    block0 = modern_block(number, 0x0F, punches)
    block1 = make_block()
    block3 = make_block()
    block3[0x47] = 0x0B
    block3[0x55] = 0xAA
    block4 = make_block()
    return (bytes(block0) + bytes(block1)
            + bytes(block3) + bytes(block4))


def punch_record(code, seconds, pm=False):
    ptd = ((code >> 8) & 0x03) << 6
    if pm:
        ptd |= 0x01
    return bytes([
        ptd, code & 0xFF, (seconds >> 8) & 0xFF, seconds & 0xFF,
    ])


def make_si9_with_punches(punch_records, number=1_999_026):
    slot = bytearray(make_si9_slot(number, punches=len(punch_records)))
    for index, record in enumerate(punch_records):
        start = 56 + index * 4
        slot[start:start + 4] = record
    return bytes(slot)


def station_config(mode=0x05):
    return {
        "mode": mode,
        "code": 12,
        "model": 0x8086,
        "serial": 72982,
        "firmware": "656",
        "time": None,
        "mem_kb": 128,
        "backup_end": 0x700,
        "backup_count": (0x700 - 0x100) // 8,
        "mem_overflow": False,
        "proto_raw": 0x15,
        "ext_proto": True,
        "auto_send": False,
        "handshake": True,
        "optical": True,
        "audible": True,
        "pw_access": False,
    }


class FakeStation:
    def __init__(self, cfg):
        self.cfg = cfg
        self.port = "/dev/fake"
        self.baudrate = 38400
        self.read_backup_called = False
        self.read_backup_raw_called = False
        self.read_backup_raw_count = 0
        self.erase_called = False
        self.closed = False
        self.records = []
        self.raw_memory = b""

    def handshake(self):
        return self.baudrate

    def read_config(self):
        return dict(self.cfg)

    def read_backup(self):
        self.read_backup_called = True
        return list(self.records)

    def read_backup_raw(self):
        self.read_backup_raw_called = True
        self.read_backup_raw_count += 1
        return bytes(self.raw_memory)

    def erase_backup(self):
        self.erase_called = True
        self.cfg["backup_end"] = 0x100
        self.cfg["backup_count"] = 0
        self.cfg["mem_overflow"] = False

    def beep(self, count=1):
        pass

    def close(self):
        self.closed = True


class ReadoutModeTests(unittest.TestCase):
    def test_readout_mode_values(self):
        self.assertTrue(is_readout_mode(0x05))
        self.assertTrue(is_readout_mode(0x15))
        for mode in (0x02, 0x03, 0x04, 0x07, 0x0A, None):
            self.assertFalse(is_readout_mode(mode), mode)

    def test_describe_reports_readout_memory_without_punches(self):
        text = describe(station_config(), "/dev/ttyUSB0", 38400)

        self.assertIn(
            "Memoire lecture ....... 192 unites de 8 octets / 16352 (1.2 %)",
            text)
        self.assertIn("1536 octets utilises", text)
        self.assertIn("fiches de lecture de puces", text)
        self.assertIn("non stocke dans chaque poincon", text)
        self.assertNotIn("Memoire station", text)

    def test_describe_keeps_punch_memory_in_control_mode(self):
        text = describe(station_config(mode=0x02), "/dev/ttyUSB0", 38400)

        self.assertIn("Memoire station ....... 192 poincons / 16352", text)
        self.assertNotIn("Memoire lecture", text)

    def _run_with_fake_station(self, argv, cfg):
        station = FakeStation(cfg)
        out = io.StringIO()
        with mock.patch("pysiconfig.protocol.SiStation", return_value=station):
            with contextlib.redirect_stdout(out):
                code = main(argv)
        return code, out.getvalue(), station

    def test_status_advertises_readout_export_and_erase(self):
        code, text, _ = self._run_with_fake_station(
            ["--port", "/dev/fake", "--etat"], station_config())

        self.assertEqual(code, 0)
        self.assertIn("Pour les exporter : --export-memoire", text)
        self.assertIn("Pour le detail par poincon : --export-detail", text)
        self.assertIn("Pour les effacer : --effacer-memoire", text)
        self.assertIn("confirmation EFFACER", text)
        self.assertNotIn("L'effacement reste desactive", text)
        self.assertNotIn("Pour exporter ou effacer la memoire", text)

    def test_status_advertises_punch_export_in_control_mode(self):
        code, text, _ = self._run_with_fake_station(
            ["--port", "/dev/fake", "--etat"], station_config(mode=0x02))

        self.assertEqual(code, 0)
        self.assertIn("Pour exporter ou effacer la memoire", text)
        self.assertNotIn("fiches de lecture", text)

    def test_export_readout_records_in_readout_mode(self):
        station = FakeStation(station_config())
        station.raw_memory = make_si9_slot() + make_siac_slot()
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "fiches.csv"
            out = io.StringIO()
            with mock.patch("pysiconfig.protocol.SiStation",
                            return_value=station):
                with contextlib.redirect_stdout(out):
                    code = main(["--port", "/dev/fake", "--export-memoire",
                                 str(filename)])

            self.assertEqual(code, 0)
            self.assertTrue(station.read_backup_raw_called)
            self.assertFalse(station.read_backup_called)
            text = filename.read_text(encoding="utf-8-sig")
            self.assertIn("adresse;puce;generation;identite;poincons", text)
            self.assertIn("1999026", text)
            self.assertIn("8533506", text)
            self.assertIn("SIAC", text)
            self.assertIn("2,89", text)
            self.assertNotIn("Jean", text)

    def test_export_detail_in_readout_mode(self):
        station = FakeStation(station_config())
        station.raw_memory = make_si9_with_punches((
            punch_record(125, 8 * 3600 + 48 * 60 + 12),
            punch_record(300, 10 * 3600 + 24 * 60, pm=True),
        )) + make_siac_slot()
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "detail.csv"
            out = io.StringIO()
            with mock.patch("pysiconfig.protocol.SiStation",
                            return_value=station):
                with contextlib.redirect_stdout(out):
                    code = main(["--port", "/dev/fake", "--export-detail",
                                 str(filename)])

            self.assertEqual(code, 0)
            self.assertTrue(station.read_backup_raw_called)
            self.assertFalse(station.read_backup_called)
            text = filename.read_text(encoding="utf-8-sig")
            self.assertTrue(text.startswith(
                "fiche;adresse;puce;generation;identite;numero_poincon;"
                "numero_poste;heure;date_tcard;problemes_fiche\n"))
            self.assertIn(
                "1;0x000100;1999026;SI9;non;1;125;08:48:12;;", text)
            self.assertIn(
                "1;0x000100;1999026;SI9;non;2;300;22:24:00;;", text)
            self.assertNotIn("7D 7B C0", text)
            self.assertIn("detail de 2 fiche(s), 21 poincon(s)", out.getvalue())

    def test_combined_exports_read_memory_once(self):
        station = FakeStation(station_config())
        station.raw_memory = make_si9_slot() + make_siac_slot()
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "fiches.csv"
            detail = Path(tmp) / "detail.csv"
            out = io.StringIO()
            with mock.patch("pysiconfig.protocol.SiStation",
                            return_value=station):
                with contextlib.redirect_stdout(out):
                    code = main([
                        "--port", "/dev/fake",
                        "--export-memoire", str(summary),
                        "--export-detail", str(detail),
                    ])

            self.assertEqual(code, 0)
            self.assertEqual(station.read_backup_raw_count, 1)
            self.assertIn(
                "adresse;puce;generation;identite;poincons",
                summary.read_text(encoding="utf-8-sig"))
            self.assertIn(
                "numero_poincon;numero_poste;heure;date_tcard",
                detail.read_text(encoding="utf-8-sig"))
            self.assertIn("2 fiche(s) de lecture", out.getvalue())
            self.assertIn("detail de 2 fiche(s), 23 poincon(s)",
                          out.getvalue())

    def test_export_detail_is_rejected_outside_readout_mode(self):
        code, text, station = self._run_with_fake_station(
            ["--port", "/dev/fake", "--export-detail", "/tmp/detail.csv"],
            station_config(mode=0x02))

        self.assertEqual(code, 1)
        self.assertIn("mode Lecture", text)
        self.assertFalse(station.read_backup_called)
        self.assertFalse(station.read_backup_raw_called)

    def test_export_still_works_in_control_mode(self):
        station = FakeStation(station_config(mode=0x02))
        station.records = [{
            "card": 123456,
            "time": datetime.datetime(2026, 11, 29, 10, 30, 0),
            "error": "",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "memoire.csv"
            out = io.StringIO()
            with mock.patch("pysiconfig.protocol.SiStation",
                            return_value=station):
                with contextlib.redirect_stdout(out):
                    code = main(["--port", "/dev/fake", "--export-memoire",
                                 str(filename)])

            self.assertEqual(code, 0)
            self.assertTrue(station.read_backup_called)
            text = filename.read_text(encoding="utf-8-sig")
            self.assertIn("123456", text)
            self.assertIn("2026-11-29", text)

    def test_erase_is_allowed_in_readout_mode(self):
        code, text, station = self._run_with_fake_station(
            ["--port", "/dev/fake", "--effacer-memoire", "--yes"],
            station_config())

        self.assertEqual(code, 0)
        self.assertTrue(station.erase_called)
        self.assertIn("La memoire contient 192 unites de 8 octets", text)
        self.assertIn("L'effacement supprimera definitivement ces fiches", text)
        self.assertIn("OK — memoire de la station effacee", text)
        self.assertIn("Memoire lecture ....... 0 unites de 8 octets / 16352",
                      text)


if __name__ == "__main__":
    unittest.main()
