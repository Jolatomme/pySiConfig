# -*- coding: utf-8 -*-
"""Tests d'intégration de la lecture des blocs avec une station factice.

Ils vérifient la stratégie de lecture (quels blocs sont demandés) sans
ouvrir de port série. Lancer avec :

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest

from pysiconfig.models.card import SI8, SI10, SIAC
from pysiconfig.models.station import C_GET_SI9, SiError
from pysiconfig.models.station_model import StationWorker


class FakeStation:
    """Station minimale qui renvoie des blocs de 128 octets."""

    def __init__(self, fail_blocks=(), punch_count=0):
        self.fail_blocks = set(fail_blocks)
        self.punch_count = punch_count
        self.calls = []

    def read_card_block(self, command, block):
        self.calls.append((command, block))
        if block in self.fail_blocks:
            raise SiError("échec simulé du bloc %d" % block)

        data = bytearray([0xEE] * 128)
        if block == 0:
            data[0x18] = 0x0F
            data[0x19:0x1C] = (8_516_912).to_bytes(3, "big")
            data[0x16] = self.punch_count
            data[0x20:0x2B] = b"Jean;Dupont;"
        return bytes(data)


class CardBlockStrategyTests(unittest.TestCase):
    def setUp(self):
        self.worker = StationWorker()

    def test_siac_reads_holder_and_battery_blocks(self):
        station = FakeStation()

        blocks = self.worker._read_card_blocks(station, SIAC)

        self.assertEqual(
            station.calls,
            [(C_GET_SI9, 0), (C_GET_SI9, 1), (C_GET_SI9, 3)],
        )
        self.assertEqual(sorted(blocks), [0, 1, 3])

    def test_siac_block_1_failure_is_tolerated(self):
        station = FakeStation(fail_blocks=(1,))

        blocks = self.worker._read_card_blocks(station, SIAC)

        self.assertEqual(sorted(blocks), [0, 3])

    def test_siac_block_3_failure_is_tolerated(self):
        station = FakeStation(fail_blocks=(3,))

        blocks = self.worker._read_card_blocks(station, SIAC)

        self.assertEqual(sorted(blocks), [0, 1])

    def test_siac_punch_blocks_follow_counter(self):
        station = FakeStation(punch_count=33)

        blocks = self.worker._read_card_blocks(station, SIAC)

        self.assertEqual(
            station.calls,
            [
                (C_GET_SI9, 0),
                (C_GET_SI9, 1),
                (C_GET_SI9, 3),
                (C_GET_SI9, 4),
                (C_GET_SI9, 5),
            ],
        )
        self.assertEqual(sorted(blocks), [0, 1, 3, 4, 5])

    def test_siac_block_0_failure_is_not_hidden(self):
        station = FakeStation(fail_blocks=(0,))

        with self.assertRaises(SiError):
            self.worker._read_card_blocks(station, SIAC)

    def test_si8_reads_blocks_0_and_1(self):
        station = FakeStation()

        blocks = self.worker._read_card_blocks(station, SI8)

        self.assertEqual(
            station.calls, [(C_GET_SI9, 0), (C_GET_SI9, 1)])
        self.assertEqual(sorted(blocks), [0, 1])

    def test_si10_reads_holder_and_all_punch_blocks(self):
        station = FakeStation()

        blocks = self.worker._read_card_blocks(station, SI10)

        self.assertEqual(
            station.calls,
            [
                (C_GET_SI9, 0),
                (C_GET_SI9, 1),
                (C_GET_SI9, 4),
                (C_GET_SI9, 5),
                (C_GET_SI9, 6),
                (C_GET_SI9, 7),
            ],
        )
        self.assertEqual(sorted(blocks), [0, 1, 4, 5, 6, 7])


if __name__ == "__main__":
    unittest.main()
