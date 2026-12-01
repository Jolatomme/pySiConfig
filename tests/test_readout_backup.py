# -*- coding: utf-8 -*-
"""Tests purs du décodage des fiches de lecture (mode Lecture).

Les images sont construites en mémoire, sans station ni puce. Le format
reproduit celui observé sur une BSM7-USB : en-tête ``EA EA EA EA``, numéro
à l'offset ``0x19``, puis blocs de 128 octets.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pysiconfig.models.card import TCARD, decode_card
from pysiconfig.models.readout_backup import (
    ReadoutBackupRecord,
    default_readout_record_filename,
    export_readout_csv,
    export_readout_punches_csv,
    parse_readout_backup,
)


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
    return bytes(modern_block(number, 0x01, punches)) + bytes(make_block())


def make_siac_slot(number=8_533_506, punches=19):
    block3 = make_block()
    block3[0x47] = 0x0B
    block3[0x55] = 0xAA
    return (bytes(modern_block(number, 0x0F, punches))
            + bytes(make_block()) + bytes(block3) + bytes(make_block()))


def punch_record(code, seconds, pm=False):
    """Poinçon de 4 octets (format SI8/SI9/SIAC)."""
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


class ReadoutBackupTests(unittest.TestCase):
    def test_parses_si9_then_siac(self):
        memory = make_si9_slot() + make_siac_slot()

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 2)
        self.assertEqual([r.address for r in records], [0x100, 0x200])
        self.assertEqual([r.size for r in records], [0x100, 0x200])
        self.assertEqual(records[0].number, 1_999_026)
        self.assertEqual(records[0].generation.key, "SI9")
        self.assertEqual(records[1].number, 8_533_506)
        self.assertEqual(records[1].generation.key, "SIAC")
        self.assertAlmostEqual(records[1].card.siac.battery_voltage, 2.89)
        self.assertEqual(records[1].problem_text(), "")

    def test_keeps_duplicate_readouts(self):
        memory = (make_si9_slot() + make_siac_slot()) * 2

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 4)
        self.assertEqual([r.address for r in records],
                         [0x100, 0x200, 0x400, 0x500])
        self.assertEqual(records[0].number, records[2].number)
        self.assertEqual(records[1].number, records[3].number)

    def test_unknown_header_is_reported_without_crashing(self):
        memory = bytes(make_block(0x00))

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0].card)
        self.assertIn("en-tête de fiche inconnu", records[0].problem_text())

    def test_truncated_first_block_is_reported(self):
        memory = make_si9_slot()[:0x80]

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].size, 0x80)
        self.assertEqual(records[0].number, 1_999_026)
        self.assertIn("fiche tronquée", records[0].problem_text())

    def test_truncated_partial_block_is_kept(self):
        memory = make_si9_slot()[:0xC0]

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].size, 0xC0)
        self.assertEqual(records[0].number, 1_999_026)
        self.assertIn("fin de mémoire incomplète", records[0].problem_text())

    def test_unknown_card_number_keeps_following_slot(self):
        unknown = bytes(modern_block(123_456, 0x01, punches=1))
        memory = unknown + make_si9_slot()

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 2)
        self.assertEqual([r.address for r in records], [0x100, 0x180])
        self.assertIsNone(records[0].card)
        self.assertIn("numéro de puce inconnu", records[0].problem_text())
        self.assertEqual(records[1].number, 1_999_026)
        self.assertEqual(records[1].problem_text(), "")

    def test_truncated_siac_reports_missing_block(self):
        memory = make_siac_slot()[:0x180]

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].size, 0x180)
        self.assertIsNone(records[0].card)
        self.assertIn("bloc 4 manquant", records[0].problem_text())

    def test_empty_memory(self):
        self.assertEqual(parse_readout_backup(b""), [])
        self.assertEqual(parse_readout_backup(bytes(make_block())), [])

    def test_export_has_no_holder_names(self):
        records = parse_readout_backup(make_si9_slot() + make_siac_slot())

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "fiches.csv"
            export_readout_csv(records, filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn("adresse;puce;generation;identite;poincons", text)
        self.assertIn("0x000100;1999026;SI9;non;4", text)
        self.assertIn("0x000200;8533506;SIAC;non;19", text)
        self.assertIn("2,89", text)
        self.assertNotIn("Jean", text)
        self.assertNotIn("Dupont", text)

    def test_export_omits_decoded_holder_names(self):
        block0 = modern_block(1_999_026, 0x01, punches=4)
        block0[0x20:0x20 + 13] = b"Alice;Martin;"
        memory = bytes(block0) + bytes(make_block())

        records = parse_readout_backup(memory)

        self.assertEqual(len(records), 1)
        self.assertTrue(records[0].holder_present)
        self.assertNotIn("Alice", records[0].label())
        self.assertNotIn("Martin", records[0].label())

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "fiches.csv"
            export_readout_csv(records, filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn("0x000100;1999026;SI9;oui;4", text)
        self.assertNotIn("Alice", text)
        self.assertNotIn("Martin", text)

    def test_detailed_export_has_one_row_per_punch(self):
        memory = make_si9_with_punches((
            punch_record(125, 8 * 3600 + 48 * 60 + 12),
            punch_record(300, 10 * 3600 + 24 * 60, pm=True),
        ))
        records = parse_readout_backup(memory)

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "detail.csv"
            export_readout_punches_csv(records, filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertTrue(text.startswith(
            "fiche;adresse;puce;generation;identite;numero_poincon;"
            "numero_poste;heure;date_tcard;problemes_fiche\n"))
        self.assertIn("1;0x000100;1999026;SI9;non;1;125;08:48:12;;", text)
        self.assertIn("1;0x000100;1999026;SI9;non;2;300;22:24:00;;", text)
        self.assertNotIn("donnee_brute", text)
        self.assertNotIn("7D 7B C0", text)
        self.assertNotIn("00 7D 7B C0", text)

    def test_detailed_export_includes_tcard_date(self):
        block0 = modern_block(6_000_123, 0x06, punches=1)
        block0[56:64] = bytes([
            31, 0, 0, 0x1A, 0xFA, 0x7B, 0xC0, 0x00,
        ])
        card = decode_card(TCARD, {
            0: bytes(block0),
            1: bytes(make_block()),
        })
        record = ReadoutBackupRecord(
            address=0x100,
            size=0x100,
            raw=bytes(block0) + bytes(make_block()),
            generation=TCARD,
            card=card,
        )

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "detail.csv"
            export_readout_punches_csv([record], filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn("1;0x000100;6000123;tCard;non;1;31;08:48:00;29/11;", text)
        self.assertNotIn("7B C0", text)

    def test_detailed_export_keeps_empty_and_undecodable_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_filename = Path(tmp) / "vide.csv"
            empty_records = parse_readout_backup(
                make_si9_slot(punches=0))
            export_readout_punches_csv(empty_records, empty_filename)
            empty_lines = empty_filename.read_text(
                encoding="utf-8-sig").splitlines()

            bad_filename = Path(tmp) / "indecodable.csv"
            bad_records = parse_readout_backup(bytes(make_block(0x00)))
            export_readout_punches_csv(bad_records, bad_filename)
            bad_lines = bad_filename.read_text(
                encoding="utf-8-sig").splitlines()

        self.assertEqual(len(empty_lines), 2)
        self.assertTrue(
            empty_lines[1].startswith("1;0x000100;1999026;SI9;non;;;;;"))
        self.assertEqual(len(bad_lines), 2)
        self.assertTrue(bad_lines[1].startswith("1;0x000100;;inconnue;"))
        self.assertIn("en-tête de fiche inconnu", bad_lines[1])

    def test_detailed_export_keeps_duplicates_and_selected_index(self):
        memory = (make_si9_with_punches((
            punch_record(125, 8 * 3600 + 48 * 60 + 12),
        )) + make_si9_with_punches((
            punch_record(126, 8 * 3600 + 49 * 60 + 12),
        )))
        records = parse_readout_backup(memory)
        self.assertEqual(len(records), 2)

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "detail.csv"
            export_readout_punches_csv(records, filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn("1;0x000100;1999026;SI9;non;1;125;08:48:12;;", text)
        self.assertIn("2;0x000200;1999026;SI9;non;1;126;08:49:12;;", text)

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "selected.csv"
            export_readout_punches_csv(
                [records[1]], filename, start_index=2)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn("2;0x000200;1999026;SI9;non;1;126;08:49:12;;", text)
        self.assertNotIn("0x000100", text)

    def test_default_record_filename_uses_address_and_card_number(self):
        records = parse_readout_backup(make_si9_slot())
        name = default_readout_record_filename(records[0])

        self.assertTrue(name.startswith("fiche-lecture-0x000100-1999026-"))
        self.assertTrue(name.endswith(".csv"))

    def test_detailed_export_hides_holder_and_raw_diagnostics(self):
        block0 = modern_block(1_999_026, 0x01, punches=1)
        block0[0x20:0x20 + 13] = b"Alice;Martin;"
        # Code 0 : le diagnostic interne cite les octets du poinçon.
        block0[56:60] = bytes([0, 0, 0x7B, 0xC0])
        records = parse_readout_backup(
            bytes(block0) + bytes(make_block()))
        record = records[0]

        self.assertIn("7B C0", record.problem_text())
        self.assertNotIn("7B C0", record.detail_problem_text())
        self.assertIn("octets masqués", record.detail_problem_text())

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "detail.csv"
            export_readout_punches_csv([record], filename)
            text = filename.read_text(encoding="utf-8-sig")

        self.assertIn(";1;;08:48:00;", text)
        self.assertNotIn("Alice", text)
        self.assertNotIn("Martin", text)
        self.assertNotIn("7B C0", text)


if __name__ == "__main__":
    unittest.main()
