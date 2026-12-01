# -*- coding: utf-8 -*-
"""Décodage des fiches de lecture stockées par une station en mode Lecture.

En mode Lecture (``0x05``), la mémoire de sauvegarde ne contient pas des
poinçons de 8 octets, mais une image de chaque puce lue. Le format observé
sur une BSM7-USB (firmware 656) est le suivant :

- une fiche commence par un en-tête dont les octets 4 à 7 valent
  ``EA EA EA EA`` ;
- le numéro de puce est stocké sur 3 octets à l'offset ``0x19`` ;
- la taille de la fiche dépend de la génération : ``0x100`` pour SI8/SI9,
  ``0x200`` pour SIAC (blocs 0/1/3/4), ``0x300`` pour SI10/SI11 ;
- les blocs de 128 octets sont rangés dans l'ordre de lecture de la puce.

Ce module est pur : il ne dialogue pas avec la station et ne dépend pas de
Qt. Les noms des porteurs sont décodés par :mod:`pysiconfig.models.card`
mais ne sont jamais écrits dans les exports. Ceux-ci ne contiennent pas non
plus les octets bruts des poinçons ou des blocs.
"""

from __future__ import annotations

import csv
import datetime
import re
from dataclasses import dataclass

from .card import (
    CardError,
    CardGeneration,
    CardReadout,
    decode_card,
    generation_for_number,
)

MARKER = b"\xEA\xEA\xEA\xEA"
SLOT_UNIT = 0x80

# Tailles candidates, de la plus probable à la plus grande. Le choix final
# est validé par la présence d'un nouvel en-tête à la fin de la fiche.
SLOT_SIZES = {
    "SI5": (0x80,),
    "SI6": (0x80, 0x100),
    "SI6*": (0x200, 0x400),
    "SI8": (0x100,),
    "SI9": (0x100,),
    "pCard": (0x100, 0x200),
    "tCard": (0x100, 0x200),
    "SIAC": (0x200, 0x400),
    "SI10": (0x300, 0x400),
    "SI11": (0x300, 0x400),
}

# Numéros de blocs correspondant aux tranches de 128 octets d'une fiche.
SLOT_BLOCKS = {
    "SI5": (0,),
    "SI6": (0,),
    "SI6*": (0, 6, 7, 2, 3, 4, 5),
    "SI8": (0, 1),
    "SI9": (0, 1),
    "pCard": (0, 1),
    "tCard": (0, 1),
    "SIAC": (0, 1, 3, 4),
    "SI10": (0, 1, 4, 5, 6, 7),
    "SI11": (0, 1, 4, 5, 6, 7),
}

# Certains diagnostics internes citent les octets fautifs. Le détail affiché
# et l'export détaillé ne doivent pas les reproduire : ils sont remplacés par
# un texte neutre.
_RAW_BYTES_RE = re.compile(
    r"(?<![0-9A-F])(?:[0-9A-F]{2} )+[0-9A-F]{2}(?![0-9A-F])")


@dataclass(frozen=True)
class ReadoutBackupRecord:
    """Une fiche de lecture, avec sa position dans la mémoire."""

    address: int
    size: int
    raw: bytes
    generation: CardGeneration | None
    card: CardReadout | None
    issues: tuple[str, ...] = ()

    @property
    def number(self):
        return self.card.number if self.card is not None else None

    @property
    def punch_count(self):
        return len(self.card.punches) if self.card is not None else 0

    @property
    def holder_present(self):
        return bool(self.card is not None and self.card.holder)

    def problem_text(self):
        problems = list(self.issues)
        if self.card is not None:
            problems.extend(self.card.issues)
        return " · ".join(problems)

    def detail_problem_text(self):
        """Diagnostics sans octets bruts, pour le détail et son export."""
        return _RAW_BYTES_RE.sub("octets masqués", self.problem_text())

    def label(self):
        if self.card is None:
            return "fiche indécodable à 0x%06X" % self.address
        return "%s · puce %d · %d poinçon(s)" % (
            self.card.generation.label, self.card.number,
            len(self.card.punches))


def _marker_at(memory, offset):
    return bytes(memory[offset + 4:offset + 8]) == MARKER


def _is_empty(memory, offset):
    return all(octet == 0xEE for octet in memory[offset:offset + SLOT_UNIT])


def _choose_size(memory, offset, generation_key):
    candidates = SLOT_SIZES.get(generation_key, ())
    remaining = len(memory) - offset

    for size in candidates:
        if size > remaining:
            continue
        if size == remaining or _marker_at(memory, offset + size):
            return size, None

    # Format non documenté : chercher le prochain en-tête au pas de 0x80.
    for size in range(SLOT_UNIT, remaining + 1, SLOT_UNIT):
        if offset + size == len(memory):
            if candidates and size < candidates[0]:
                return size, ("fiche tronquée (0x%X octets au lieu de 0x%X)"
                              % (size, candidates[0]))
            return size, "taille de fiche déduite de la fin de mémoire"
        if _marker_at(memory, offset + size):
            return size, ("taille de fiche déduite de l'en-tête suivant "
                          "(0x%X octets)" % size)

    # Dernière fiche incomplète : conserver les octets restants pour que le
    # décodage puisse au moins exploiter les blocs complets.
    if remaining >= SLOT_UNIT:
        return remaining, ("fin de mémoire incomplète (0x%X octets)"
                           % remaining)
    return None, "taille de fiche inconnue"


def _slot_blocks(raw, generation):
    count = len(raw) // SLOT_UNIT
    blocks = list(SLOT_BLOCKS.get(generation.key, ()))
    if len(blocks) < count:
        blocks.extend(range(len(blocks), count))
    result = {}
    for index, block_number in enumerate(blocks[:count]):
        start = index * SLOT_UNIT
        result[block_number] = raw[start:start + SLOT_UNIT]
    return result


def parse_readout_backup(memory, base_address=0x100):
    """Analyse une copie brute de la mémoire de lecture.

    ``memory`` commence à ``base_address`` (0x100 par défaut) et s'arrête au
    pointeur mémoire. Les fiches indécodables sont conservées avec leurs
    problèmes, sans interrompre l'analyse des fiches suivantes.
    """
    memory = bytes(memory)
    records = []
    offset = 0

    while offset < len(memory):
        remaining = len(memory) - offset
        if _is_empty(memory, offset):
            break
        if remaining < SLOT_UNIT:
            records.append(ReadoutBackupRecord(
                address=base_address + offset,
                size=remaining,
                raw=memory[offset:],
                generation=None,
                card=None,
                issues=("fin de mémoire incomplète",),
            ))
            break
        if not _marker_at(memory, offset):
            records.append(ReadoutBackupRecord(
                address=base_address + offset,
                size=0,
                raw=memory[offset:offset + SLOT_UNIT],
                generation=None,
                card=None,
                issues=("en-tête de fiche inconnu (marqueur de fiche absent)",),
            ))
            break

        number = int.from_bytes(memory[offset + 0x19:offset + 0x1C], "big")
        generation = generation_for_number(number)
        if generation is None:
            size, issue = _choose_size(memory, offset, "")
            issues = ["numéro de puce inconnu (%d)" % number]
            if issue:
                issues.append(issue)
            records.append(ReadoutBackupRecord(
                address=base_address + offset,
                size=size or 0,
                raw=memory[offset:offset + (size or 0)],
                generation=None,
                card=None,
                issues=tuple(issues),
            ))
            if not size:
                break
            offset += size
            continue

        size, size_issue = _choose_size(memory, offset, generation.key)
        if size is None:
            records.append(ReadoutBackupRecord(
                address=base_address + offset,
                size=0,
                raw=memory[offset:offset + SLOT_UNIT],
                generation=generation,
                card=None,
                issues=(size_issue,),
            ))
            break

        raw = memory[offset:offset + size]
        issues = []
        if size_issue:
            issues.append(size_issue)
        try:
            card = decode_card(generation, _slot_blocks(raw, generation))
        except CardError as exc:
            card = None
            issues.append(str(exc))
        records.append(ReadoutBackupRecord(
            address=base_address + offset,
            size=size,
            raw=raw,
            generation=generation,
            card=card,
            issues=tuple(issues),
        ))
        offset += size

    return records


def _battery_text(card):
    if card is None or card.siac is None:
        return ""
    voltage = card.siac.battery_voltage
    if voltage is None:
        return ""
    return ("%.2f" % voltage).replace(".", ",")


def _identite_text(record):
    if record.card is None:
        return ""
    return "oui" if record.holder_present else "non"


def _poste_text(punch):
    return "" if punch.control is None else str(punch.control)


def _punch_time_text(punch):
    if punch.time is None:
        return ""
    return punch.time.clock_text()


def _punch_date_text(punch):
    if punch.date is None:
        return ""
    return punch.date.display()


def export_readout_csv(records, filename):
    """Écrit les fiches de lecture dans un CSV, sans les noms des porteurs."""
    with open(filename, "w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow([
            "adresse", "puce", "generation", "identite", "poincons",
            "depart", "arrivee", "batterie_v", "problemes",
        ])
        for record in records:
            card = record.card
            writer.writerow([
                "0x%06X" % record.address,
                "" if card is None else card.number,
                (record.generation.label if record.generation
                 else "inconnue"),
                _identite_text(record),
                record.punch_count if card is not None else "",
                card.start.display() if card is not None and card.start else "",
                card.finish.display() if card is not None and card.finish else "",
                _battery_text(card),
                record.problem_text(),
            ])
    return filename


def export_readout_punches_csv(records, filename, start_index=1):
    """Écrit une ligne par poinçon, sans nom de porteur ni donnée brute.

    ``start_index`` permet de conserver le rang d'origine d'une fiche lors
    d'un export isolé. Les fiches sans poinçon et les fiches indécodables
    produisent une ligne avec les champs de poinçon vides.
    """
    with open(filename, "w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow([
            "fiche", "adresse", "puce", "generation", "identite",
            "numero_poincon", "numero_poste", "heure", "date_tcard",
            "problemes_fiche",
        ])
        for rank, record in enumerate(records, start_index):
            card = record.card
            base = [
                rank,
                "0x%06X" % record.address,
                "" if card is None else card.number,
                record.generation.label if record.generation else "inconnue",
                _identite_text(record),
            ]
            problems = record.detail_problem_text()
            if card is None or not card.punches:
                writer.writerow(base + ["", "", "", "", problems])
                continue
            for punch_index, punch in enumerate(card.punches, 1):
                writer.writerow(base + [
                    punch_index,
                    _poste_text(punch),
                    _punch_time_text(punch),
                    _punch_date_text(punch),
                    problems,
                ])
    return filename


def default_readout_record_filename(record):
    """Nom de fichier proposé pour l'export d'une seule fiche."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    number = record.number if record.number is not None else "inconnue"
    return "fiche-lecture-0x%06X-%s-%s.csv" % (
        record.address, number, stamp)
