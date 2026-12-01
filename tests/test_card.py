# -*- coding: utf-8 -*-
"""Tests purs du décodage des puces SI.

Ils ne nécessitent ni station, ni puce, ni Qt : les images de blocs sont
construites en mémoire. Lancer avec :

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest

from pysiconfig.models.card import (
    PCARD,
    SI10,
    SI11,
    SI6,
    SI8,
    SI9,
    SIAC,
    TCARD,
    decode_card,
)


def make_block(fill=0xEE):
    return bytearray([fill] * 128)


def put(block, offset, data):
    block[offset:offset + len(data)] = data


def modern_block(number, series, holder=b"", punches=0):
    block = make_block()
    block[0x18] = series
    put(block, 0x19, int(number).to_bytes(3, "big"))
    block[0x16] = punches
    if holder:
        put(block, 0x20, holder)
    return block


def put_holder(block0, block1, text):
    """Écrit une chaîne de porteur à cheval sur les blocs 0 et 1.

    La zone commence à l'offset ``0x20`` du bloc 0 et couvre 128 octets :
    96 octets dans le bloc 0, puis 32 octets dans le bloc 1.
    """
    data = text.encode("latin-1")
    put(block0, 0x20, data[:0x60])
    if len(data) > 0x60:
        put(block1, 0, data[0x60:0x60 + 0x80])


def siac_block3(battery_raw=0x0C, low_byte=0xAA):
    block = make_block()
    put(block, 0x3C, bytes([24, 3, 15, 1]))  # 15/03/2024
    put(block, 0x40, bytes([1, 6, 4, 3]))    # matériel 1.6, logiciel 4.3
    block[0x47] = battery_raw
    block[0x55] = low_byte
    return block


class HolderTests(unittest.TestCase):
    def test_si6_fixed_fields(self):
        block = make_block()
        put(block, 10, bytes([0x00, 0x07, 0xA1, 0x3D]))  # 500029
        block[18] = 0
        put(block, 0x30, b"Lef\xe8vre".ljust(20, b" "))
        put(block, 0x44, b"\xc9lodie".ljust(20, b" "))

        readout = decode_card(SI6, {0: bytes(block)})

        self.assertIsNotNone(readout.holder)
        self.assertEqual(readout.holder.first_name, "Élodie")
        self.assertEqual(readout.holder.last_name, "Lefèvre")
        self.assertEqual(readout.holder.display_name, "Élodie Lefèvre")
        self.assertEqual(readout.issues, [])

    def test_si6_without_holder(self):
        block = make_block()
        put(block, 10, bytes([0x00, 0x07, 0xA1, 0x3D]))
        block[18] = 0

        readout = decode_card(SI6, {0: bytes(block)})

        self.assertIsNone(readout.holder)

    def test_modern_holders(self):
        cases = (
            (SI8, 2_345_678, 0x02),
            (SI9, 1_234_567, 0x01),
            (PCARD, 4_567_890, 0x04),
            (TCARD, 6_123_456, 0x06),
            (SI10, 7_123_456, 0x0F),
            (SI11, 9_123_456, 0x0F),
        )
        for generation, number, series in cases:
            with self.subTest(generation=generation.label):
                block = modern_block(
                    number, series, b"Jean;Dupont;" + b"\xEE" * 14)
                readout = decode_card(generation, {0: bytes(block)})
                self.assertIsNotNone(readout.holder)
                self.assertEqual(readout.holder.first_name, "Jean")
                self.assertEqual(readout.holder.last_name, "Dupont")
                self.assertEqual(readout.issues, [])

    def test_siac_holder_and_battery(self):
        block0 = modern_block(
            8_516_912,
            0x0F,
            b"Kamil;Pipek;M;19730831;OK Lokomotiva Pardubice;"
            b"kamil.pipek@gmail.com;+420605205522;Lazne Bohdane",
        )
        readout = decode_card(
            SIAC, {0: bytes(block0), 3: bytes(siac_block3())})

        self.assertEqual(readout.holder.first_name, "Kamil")
        self.assertEqual(readout.holder.last_name, "Pipek")
        self.assertAlmostEqual(readout.siac.battery_voltage, 2.98)
        self.assertEqual(readout.siac.battery_raw, 0x0C)
        self.assertEqual(readout.siac.battery_mv, 2980)
        self.assertFalse(readout.siac.low_battery)
        self.assertEqual(readout.issues, [])

    def test_siac_holder_spanning_block_1(self):
        first_name = "A" * 100
        block0 = modern_block(8_516_912, 0x0F)
        block1 = make_block()
        put_holder(block0, block1, first_name + ";Dupont;")

        readout = decode_card(
            SIAC,
            {0: bytes(block0), 1: bytes(block1), 3: bytes(siac_block3())},
        )

        self.assertEqual(readout.holder.first_name, first_name)
        self.assertEqual(readout.holder.last_name, "Dupont")

    def test_pcard_holder_spanning_block_1(self):
        # Le tableau officiel SPORTident autorise 128 octets pour la pCard,
        # alors que sportident.js n'en lit que 24. On suit le tableau officiel.
        first_name = "A" * 100
        block0 = modern_block(4_567_890, 0x04)
        block1 = make_block()
        put_holder(block0, block1, first_name + ";Dupont;")

        readout = decode_card(
            PCARD, {0: bytes(block0), 1: bytes(block1)})

        self.assertEqual(readout.holder.first_name, first_name)
        self.assertEqual(readout.holder.last_name, "Dupont")

    def test_siac_missing_block_1_keeps_complete_names(self):
        block0 = modern_block(8_516_912, 0x0F, b"Jean;Dupont;")

        readout = decode_card(
            SIAC, {0: bytes(block0), 3: bytes(siac_block3())})

        self.assertEqual(readout.holder.first_name, "Jean")
        self.assertEqual(readout.holder.last_name, "Dupont")
        self.assertEqual(readout.issues, [])

    def test_siac_missing_block_1_drops_truncated_last_name(self):
        block0 = modern_block(8_516_912, 0x0F, b"Jean;Dup")

        readout = decode_card(
            SIAC, {0: bytes(block0), 3: bytes(siac_block3())})

        self.assertEqual(readout.holder.first_name, "Jean")
        self.assertIsNone(readout.holder.last_name)
        self.assertTrue(
            any("bloc 1 non lu" in issue for issue in readout.issues))

    def test_truncated_last_name_with_block_1_padding(self):
        block0 = modern_block(8_516_912, 0x0F, b"Jean;Dup")
        block1 = make_block()

        readout = decode_card(
            SIAC,
            {
                0: bytes(block0),
                1: bytes(block1),
                3: bytes(siac_block3()),
            },
        )

        self.assertEqual(readout.holder.first_name, "Jean")
        self.assertIsNone(readout.holder.last_name)
        self.assertTrue(
            any("délimiteur final absent" in issue
                for issue in readout.issues))

    def test_last_name_only(self):
        block = modern_block(2_345_678, 0x02, b";Dupont;")
        readout = decode_card(SI8, {0: bytes(block)})
        self.assertIsNone(readout.holder.first_name)
        self.assertEqual(readout.holder.last_name, "Dupont")

    def test_no_holder_is_not_an_issue(self):
        block = modern_block(2_345_678, 0x02)
        readout = decode_card(SI8, {0: bytes(block)})
        self.assertIsNone(readout.holder)
        self.assertEqual(readout.issues, [])


class SiacBatteryTests(unittest.TestCase):
    def _read(self, battery_raw, low_byte=0xAA):
        block0 = modern_block(8_516_912, 0x0F)
        return decode_card(
            SIAC,
            {
                0: bytes(block0),
                3: bytes(siac_block3(battery_raw, low_byte)),
            },
        )

    def test_voltage_values(self):
        for raw, expected in ((0x06, 2.44), (0x09, 2.71),
                              (0x0B, 2.89), (0x0C, 2.98),
                              (0x0D, 3.07)):
            with self.subTest(raw=raw):
                readout = self._read(raw)
                self.assertAlmostEqual(
                    readout.siac.battery_voltage, expected)
                self.assertEqual(readout.siac.battery_raw, raw)

    def test_unmeasured_values(self):
        for raw in (0x00, 0xEE, 0xFF):
            with self.subTest(raw=raw):
                readout = self._read(raw)
                self.assertIsNone(readout.siac.battery_voltage)
                self.assertEqual(readout.siac.battery_raw, raw)
        self.assertTrue(
            any("non mesurée" in issue
                for issue in self._read(0x00).issues))

    def test_low_battery_flag(self):
        self.assertFalse(self._read(0x0C, 0xAA).siac.low_battery)
        self.assertTrue(self._read(0x0C, 0x6C).siac.low_battery)
        unknown = self._read(0x0C, 0x00)
        self.assertIsNone(unknown.siac.low_battery)
        self.assertTrue(
            any("batterie faible" in issue for issue in unknown.issues))


if __name__ == "__main__":
    unittest.main()
