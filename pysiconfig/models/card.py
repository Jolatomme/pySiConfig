# -*- coding: utf-8 -*-
"""Lecture et décodage des puces SI.

Ce module est volontairement pur : il reçoit les blocs de 128 octets lus
dans la station et retourne un :class:`CardReadout`. Aucun accès série ni
Qt n'y figure.

Les offsets et les règles proviennent de la documentation constructeur
SPORTident (protocole étendu et blocs de 128 octets), des spécifications
Chron'o (SI-003) et de la disposition des données de porteur publiée par
SPORTident / sportident.js. Seuls le prénom et le nom sont décodés, et
uniquement lorsqu'ils sont réellement présents dans la puce. Les autres
données personnelles (club, courriel, téléphone…) ne sont pas affichées
et les noms ne sont jamais écrits dans le journal.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, replace

BLOCK_LEN = 128
HALF_DAY_SECONDS = 43_200
RESET_TIME = 0xEEEE
RESET_RECORD = b"\xEE\xEE\xEE\xEE"

_WEEKDAYS = (
    "dimanche", "lundi", "mardi", "mercredi",
    "jeudi", "vendredi", "samedi",
)


class CardError(Exception):
    """Erreur de lecture ou de décodage d'une puce."""


@dataclass(frozen=True)
class CardGeneration:
    """Génération de puce et capacité associée."""

    key: str
    label: str
    series: int | None
    max_punches: int | None


SI5 = CardGeneration("SI5", "SI5", None, 36)
SI6 = CardGeneration("SI6", "SI6", None, 192)
SI6_STAR = CardGeneration("SI6*", "SI6*", None, 192)
SI8 = CardGeneration("SI8", "SI8", 0x02, 30)
SI9 = CardGeneration("SI9", "SI9", 0x01, 50)
PCARD = CardGeneration("pCard", "pCard", 0x04, 20)
TCARD = CardGeneration("tCard", "tCard", 0x06, 25)
SI10 = CardGeneration("SI10", "SI10", 0x0F, 128)
SIAC = CardGeneration("SIAC", "SIAC", 0x0F, 128)
SI11 = CardGeneration("SI11", "SI11", 0x0F, 128)
FCARD = CardGeneration("fCard", "fCard", 0x0E, None)

GENERATIONS = {
    generation.key: generation
    for generation in (
        SI5, SI6, SI6_STAR, SI8, SI9, PCARD, TCARD,
        SI10, SIAC, SI11, FCARD,
    )
}

# Plages des numéros imprimés (protocole §6). Les SI5 dépendent du CNS et
# sont traitées à part.
_NUMBER_RANGES = (
    (500_001, 999_999, SI6),
    (1_000_000, 1_999_999, SI9),
    (2_000_000, 2_999_999, SI8),
    (4_000_000, 4_999_999, PCARD),
    (6_000_000, 6_999_999, TCARD),
    (7_000_000, 7_999_999, SI10),
    (8_000_000, 8_999_999, SIAC),
    (9_000_000, 9_999_999, SI11),
    (14_000_000, 14_999_999, FCARD),
    (16_711_680, 16_777_215, SI6_STAR),
)

_SI5_MAX_CNS = 4
_SI5_FIRST_PREFIXED_CNS = 2
_SI5_CNS_WEIGHT = 100_000
_SI5_MAX_NUMBER = 65_000


def _si5_in_range(number):
    cns, nr = divmod(number, _SI5_CNS_WEIGHT)
    band_ok = cns == 0 or _SI5_FIRST_PREFIXED_CNS <= cns <= _SI5_MAX_CNS
    return band_ok and 1 <= nr <= _SI5_MAX_NUMBER


def generation_for_number(number):
    """Génération correspondant à un numéro imprimé, ou ``None``."""
    if _si5_in_range(number):
        return SI5
    for low, high, generation in _NUMBER_RANGES:
        if low <= number <= high:
            return generation
    return None


def decode_card_number(raw4):
    """Décode les 4 octets du numéro de puce du protocole.

    Retourne ``(numéro_imprimé, génération)``. Pour une SI5, l'octet 0 vaut
    0 et l'octet 1 est le CNS ; pour les autres générations, l'octet 0 est
    le marqueur de série et les octets 1 à 3 le numéro.
    """
    raw = bytes(raw4)
    if len(raw) < 4:
        raise CardError("numéro de puce incomplet")
    marker, first, second, third = raw[:4]
    if marker == 0 and first <= _SI5_MAX_CNS:
        number = (second << 8) | third
        if first >= _SI5_FIRST_PREFIXED_CNS:
            number += _SI5_CNS_WEIGHT * first
    else:
        number = (first << 16) | (second << 8) | third
    generation = generation_for_number(number)
    if generation is None:
        raise CardError(
            "numéro de puce inconnu (%s)" % raw[:4].hex(" ").upper())
    return number, generation


@dataclass(frozen=True)
class CardTime:
    """Heure SPORTident sur une demi-journée.

    ``pm`` vaut ``None`` quand la source ne donne pas l'alternance matin /
    après-midi (puce SI5) ; l'affichage est alors suffixé par « ? ».
    """

    seconds: int
    subsecond: int | None = None
    ptd: int | None = None
    pm: bool | None = None
    day: str | None = None

    def as_time(self):
        hour = self.seconds // 3600 + (12 if self.pm else 0)
        minute = (self.seconds % 3600) // 60
        second = self.seconds % 60
        microsecond = (
            0 if self.subsecond is None
            else min(999_999, round(self.subsecond / 256 * 1_000_000)))
        return datetime.time(hour % 24, minute, second, microsecond)

    def display(self):
        hour = self.seconds // 3600 + (12 if self.pm else 0)
        text = "%02d:%02d:%02d" % (
            hour, (self.seconds % 3600) // 60, self.seconds % 60)
        if self.subsecond is not None:
            text += ",%03d" % min(999, round(self.subsecond / 256 * 1000))
        if self.pm is None:
            text += " ?"
        return text

    def clock_text(self):
        """Heure lisible ``HH:MM:SS``, sans fraction ni date."""
        hour = self.seconds // 3600 + (12 if self.pm else 0)
        text = "%02d:%02d:%02d" % (
            hour, (self.seconds % 3600) // 60, self.seconds % 60)
        if self.pm is None:
            text += " ?"
        return text

    @property
    def moment(self):
        if self.pm is None:
            return None
        return "après-midi" if self.pm else "matin"

    def tooltip(self):
        parts = [self.display()]
        if self.day:
            parts.append("jour : %s" % self.day)
        if self.moment:
            parts.append("moment : %s" % self.moment)
        elif self.ptd is None:
            parts.append("matin / après-midi indéterminé")
        return " · ".join(parts)


@dataclass(frozen=True)
class TCardDate:
    """Date d'un poinçon tCard : année 0–15, sans décennie."""

    year: int
    month: int
    day: int

    def display(self):
        return "%02d/%02d" % (self.day, self.month)

    def tooltip(self):
        return ("date tCard : %02d/%02d, année %d (sans décennie)"
                % (self.day, self.month, self.year))


@dataclass
class CardPunch:
    control: int | None
    time: CardTime | None
    raw: bytes
    date: TCardDate | None = None

    def control_text(self):
        return str(self.control) if self.control is not None else "—"

    def time_text(self):
        return self.time.display() if self.time is not None else "—"

    def date_text(self):
        return self.date.display() if self.date is not None else ""

    def tooltip(self):
        parts = []
        if self.control is not None:
            parts.append("code %d" % self.control)
        else:
            parts.append("code absent")
        parts.append(self.time.tooltip() if self.time else "heure absente")
        if self.date is not None:
            parts.append(self.date.tooltip())
        parts.append("brut : %s" % self.raw.hex(" ").upper())
        return " · ".join(parts)


@dataclass(frozen=True)
class CardHolder:
    """Nom du porteur éventuellement stocké dans la puce.

    Les deux champs sont indépendants : une puce peut ne contenir qu'un
    prénom, qu'un nom, ou aucun des deux. Aucune valeur n'est inventée.
    """

    first_name: str | None = None
    last_name: str | None = None

    @property
    def display_name(self):
        parts = [part for part in (self.first_name, self.last_name) if part]
        return " ".join(parts) if parts else None


@dataclass
class SiacInfo:
    clear_reserve: CardTime | None
    start_reserve: CardTime | None
    finish_reserve: CardTime | None
    battery_date: datetime.date | None
    hw_version: int
    sw_version: int
    battery_voltage: float | None
    battery_raw: int | None
    low_battery: bool | None

    @property
    def battery_mv(self):
        """Tension en millivolts, conservée pour les appelants existants."""
        if self.battery_voltage is None:
            return None
        return round(self.battery_voltage * 1000)


@dataclass
class CardReadout:
    number: int
    generation: CardGeneration
    clear: CardTime | None
    check: CardTime | None
    start: CardTime | None
    finish: CardTime | None
    punches: list[CardPunch]
    siac: SiacInfo | None
    issues: list[str]
    blocks: dict[int, bytes]
    insert_raw: bytes | None = None
    series: int | None = None
    counter: int | None = None
    holder: CardHolder | None = None

    @property
    def block_numbers(self):
        return list(self.blocks)


# ---------------------------------------------------------------------------
# Décodage des enregistrements
# ---------------------------------------------------------------------------
def _be16(high, low):
    return (high << 8) | low


def _record(block, offset, length):
    return bytes(block[offset:offset + length]).ljust(length, b"\xEE")


def _is_reset(record):
    return all(octet == 0xEE for octet in record)


def _crop_text(raw):
    """Décode un champ texte et s'arrête au premier octet de remplissage.

    Les puces utilisent 0x00, 0xEE ou 0xFF comme remplissage. Les caractères
    non imprimables sont écartés pour ne jamais afficher de données binaires.
    """
    data = bytes(raw)
    end = len(data)
    for index, octet in enumerate(data):
        if octet in (0x00, 0xEE, 0xFF):
            end = index
            break
    text = data[:end].decode("latin-1")
    return "".join(character for character in text if character.isprintable())


def _text_field(raw):
    text = _crop_text(raw).strip()
    return text or None


def _holder_from_semicolon(raw, issues, complete=True):
    """Décode ``prénom;nom;…`` et retourne un :class:`CardHolder` ou ``None``."""
    text = _crop_text(raw)
    if ";" not in text:
        return None

    parts = [part.strip() for part in text.split(";")]
    first_name = parts[0] or None
    last_name = parts[1] if len(parts) > 1 else None
    last_name = last_name or None

    if last_name is not None and text.count(";") < 2:
        # Aucun point-virgule après le nom : la chaîne est incomplète, le nom
        # peut être tronqué. On ne l'affiche pas.
        last_name = None
        if not complete:
            issues.append(
                "bloc 1 non lu : le nom du porteur peut être incomplet")
        else:
            issues.append(
                "nom du porteur incomplet (délimiteur final absent)")

    if first_name is None and last_name is None:
        return None
    return CardHolder(first_name=first_name, last_name=last_name)


def _holder_bytes(blocks, offset, length):
    """Lit ``length`` octets à partir de ``offset``, sur un ou plusieurs blocs."""
    data = bytearray()
    block_number, within = divmod(offset, BLOCK_LEN)
    remaining = length
    complete = True
    while remaining > 0:
        block = blocks.get(block_number)
        if block is None or len(block) <= within:
            complete = False
            break
        # Une image de puce fait exactement 128 octets par bloc. On ignore
        # tout octet excédentaire afin de ne jamais lire au-delà du bloc.
        limit = min(len(block), BLOCK_LEN)
        chunk = bytes(block[within:min(within + remaining, limit)])
        if not chunk:
            complete = False
            break
        data.extend(chunk)
        remaining -= len(chunk)
        block_number += 1
        within = 0
    return bytes(data), complete


def _fill_holder(readout, block0, blocks, issues):
    """Décode le nom du porteur selon la génération de la puce."""
    key = readout.generation.key

    if key in ("SI6", "SI6*"):
        last_name = _text_field(_record(block0, 0x30, 20))
        first_name = _text_field(_record(block0, 0x44, 20))
        if first_name or last_name:
            readout.holder = CardHolder(
                first_name=first_name, last_name=last_name)
        return

    if key in ("SI8", "SI9", "tCard"):
        # Zone de 24 octets : « prénom;nom; ».
        raw = _record(block0, 0x20, 0x18)
        readout.holder = _holder_from_semicolon(raw, issues)
        return

    if key in ("pCard", "SI10", "SI11", "SIAC"):
        # Zone de 128 octets, à cheval sur les blocs 0 et 1.
        raw, complete = _holder_bytes(blocks, 0x20, 0x80)
        if raw:
            readout.holder = _holder_from_semicolon(
                raw, issues, complete=complete)


def _decode_time(seconds, subsecond, ptd, raw, issues):
    if seconds == RESET_TIME:
        return None
    if seconds >= HALF_DAY_SECONDS:
        issues.append(
            "heure hors plage dans %s" % bytes(raw).hex(" ").upper())
        return None
    pm = bool(ptd & 0x01) if ptd is not None else None
    day = None
    if ptd is not None:
        index = (ptd >> 1) & 0x07
        if index != 0x07:
            day = _WEEKDAYS[index]
    return CardTime(seconds, subsecond, ptd, pm, day)


def _time2(block, offset, issues):
    raw = _record(block, offset, 2)
    return _decode_time(_be16(raw[0], raw[1]), None, None, raw, issues)


def _special_time(record, start_or_finish, issues):
    record = bytes(record)
    if _is_reset(record):
        return None
    ptd, code_or_fraction, high, low = record
    subsecond = (
        code_or_fraction
        if start_or_finish and (ptd & 0x80) else None)
    return _decode_time(_be16(high, low), subsecond, ptd, record, issues)


def _punch4(record, issues):
    record = bytes(record)
    if _is_reset(record):
        return CardPunch(None, None, record)
    ptd, code_low, high, low = record
    time = _decode_time(_be16(high, low), None, ptd, record, issues)
    high_code = (ptd >> 6) & 0x03
    code = code_low + 256 * high_code
    if code == 0:
        issues.append(
            "code de contrôle 0 dans un poinçon (%s)"
            % record.hex(" ").upper())
        code = None
    elif code >= 512:
        issues.append(
            "code de contrôle réservé %d (≥ 512) dans un poinçon (%s)"
            % (code, record.hex(" ").upper()))
    return CardPunch(code, time, record)


def _tcard_punch(record, issues):
    record = bytes(record)
    if len(record) < 8:
        record = record.ljust(8, b"\xEE")
    if _is_reset(record):
        return CardPunch(None, None, record)
    code = record[0]
    control = code if 1 <= code <= 255 else None
    if control is None:
        issues.append(
            "code de contrôle tCard invalide (%s)"
            % record.hex(" ").upper())
    time = _decode_time(
        _be16(record[5], record[6]), record[7], None, record, issues)
    if time is not None:
        time = replace(time, pm=bool(record[4] & 0x01))
    high, low = record[3], record[4]
    year = (high >> 2) & 0x0F
    month = ((high & 0x03) << 2) | (low >> 6)
    day = (low >> 1) & 0x1F
    date = None
    if month == 0 and day == 0:
        date = None
    elif 1 <= month <= 12 and 1 <= day <= 31:
        date = TCardDate(year, month, day)
    else:
        issues.append(
            "date de poinçon tCard invalide (%s)"
            % record.hex(" ").upper())
    return CardPunch(control, time, record, date)


def _punch_record(blocks, area_blocks, start, record_len, index):
    offset = start + index * record_len
    block_index, within = divmod(offset, BLOCK_LEN)
    if block_index >= len(area_blocks):
        raise CardError(
            "poinçon %d hors des blocs lus" % (index + 1))
    block_number = area_blocks[block_index]
    block = blocks.get(block_number)
    if block is None:
        raise CardError(
            "bloc %d manquant : la puce a probablement été retirée "
            "pendant la lecture" % block_number)
    record = block[within:within + record_len]
    if len(record) < record_len:
        raise CardError("bloc %d incomplet" % block_number)
    return bytes(record)


def _clamp_counter(counter, capacity, issues):
    if counter > capacity:
        issues.append(
            "compteur de poinçons %d supérieur à la capacité %d ; "
            "seuls %d poinçons sont lus"
            % (counter, capacity, capacity))
        return capacity
    return counter


def _check_series(readout, block0, issues):
    if readout.generation.series is None:
        return
    series = block0[24]
    if series != readout.generation.series:
        issues.append(
            "l'octet de série 0x%02X du bloc 0 ne correspond pas à %s "
            "(0x%02X attendu)"
            % (series, readout.generation.label,
               readout.generation.series))


def _fill_si5(readout, block, issues):
    readout.check = _time2(block, 25, issues)
    readout.start = _time2(block, 19, issues)
    readout.finish = _time2(block, 21, issues)

    # Le compteur SI5 contient le nombre de poinçons + 1.
    counter = max(0, block[23] - 1)
    readout.counter = counter
    count = _clamp_counter(counter, SI5.max_punches, issues)
    for index in range(count):
        if index < 30:
            group = 32 + (index // 5) * 16
            offset = group + 1 + (index % 5) * 3
            raw = _record(block, offset, 3)
            code = raw[0]
            if code == 0:
                break
            time = _decode_time(
                _be16(raw[1], raw[2]), None, None, raw, issues)
            readout.punches.append(CardPunch(code, time, raw + b"\x00"))
        else:
            offset = 32 + (index - 30) * 16
            code = block[offset]
            if code == 0:
                break
            readout.punches.append(
                CardPunch(code, None, bytes([code, 0, 0, 0])))


def _fill_si6(readout, block0, blocks, issues):
    readout.check = _special_time(_record(block0, 28, 4), False, issues)
    readout.start = _special_time(_record(block0, 24, 4), True, issues)
    readout.finish = _special_time(_record(block0, 20, 4), True, issues)
    readout.clear = _special_time(_record(block0, 32, 4), False, issues)

    counter = block0[18]
    readout.counter = counter
    extra = [number for number in (2, 3, 4, 5) if number in blocks]
    if extra and len(extra) != 4:
        raise CardError(
            "lecture incomplète : les blocs 2 à 5 n'ont pas tous été lus")
    capacity = 192 if extra else 64
    count = _clamp_counter(counter, capacity, issues)
    area = (6, 7, 2, 3, 4, 5)
    for index in range(count):
        record = _punch_record(blocks, area, 0, 4, index)
        readout.punches.append(_punch4(record, issues))


def _fill_modern(readout, block0, blocks, punch_blocks, start,
                 issues, decoder=_punch4, record_len=4):
    _check_series(readout, block0, issues)
    readout.check = _special_time(_record(block0, 8, 4), False, issues)
    readout.start = _special_time(_record(block0, 12, 4), True, issues)
    readout.finish = _special_time(_record(block0, 16, 4), True, issues)

    counter = block0[22]
    readout.counter = counter
    capacity = readout.generation.max_punches or 0
    count = _clamp_counter(counter, capacity, issues)
    for index in range(count):
        record = _punch_record(
            blocks, punch_blocks, start, record_len, index)
        readout.punches.append(decoder(record, issues))


def _decode_date(record, issues):
    record = bytes(record)
    if _is_reset(record):
        return None
    year = 2000 + record[0]
    month, day = record[1], record[2]
    try:
        return datetime.date(year, month, day)
    except ValueError:
        issues.append(
            "date de batterie SIAC invalide (%s)"
            % record.hex(" ").upper())
        return None


def _fill_siac(readout, blocks, issues):
    block = blocks.get(3)
    if block is None:
        issues.append(
            "bloc 3 (informations SIAC : batterie, réserves) non lu")
        return

    battery_date = _decode_date(_record(block, 0x3C, 4), issues)

    # MVBAT est un octet unique à l'offset 0x47 du bloc 3. La tension réelle
    # vaut 1,9 V + 0,09 V par unité (documentation SPORTident / QuickEvent).
    # Les valeurs 0x00, 0xEE et 0xFF signifient « non mesurée ».
    battery_raw = block[0x47]
    if battery_raw in (0x00, 0xEE, 0xFF):
        battery_voltage = None
        if battery_raw == 0x00:
            issues.append(
                "tension de pile SIAC non mesurée (valeur brute 0x00)")
    else:
        battery_voltage = 1.9 + battery_raw * 0.09

    low_byte = block[0x55]
    if low_byte == 0xAA:
        low_battery = False
    elif low_byte == 0x6C:
        low_battery = True
    else:
        low_battery = None
        issues.append(
            "octet de batterie faible SIAC inconnu (0x%02X)" % low_byte)

    readout.siac = SiacInfo(
        clear_reserve=_special_time(_record(block, 0x38, 4), False, issues),
        start_reserve=_special_time(_record(block, 0x58, 4), True, issues),
        finish_reserve=_special_time(_record(block, 0x5C, 4), True, issues),
        battery_date=battery_date,
        hw_version=_be16(block[0x40], block[0x41]),
        sw_version=_be16(block[0x42], block[0x43]),
        battery_voltage=battery_voltage,
        battery_raw=battery_raw,
        low_battery=low_battery,
    )


def decode_card(generation, blocks, insert_raw=None):
    """Décode une image de puce et retourne un :class:`CardReadout`.

    ``blocks`` associe le numéro de bloc à ses 128 octets. Une incohérence
    qui rend l'image inutilisable lève :class:`CardError` ; les problèmes
    non bloquants sont placés dans ``readout.issues``.
    """
    if generation.key == "fCard":
        raise CardError("les puces fCard ne sont pas prises en charge")

    block0 = blocks.get(0)
    if block0 is None or len(block0) < BLOCK_LEN:
        raise CardError("bloc 0 manquant ou incomplet : lecture interrompue")

    if generation.key == "SI5":
        raw4 = bytes([0, block0[6], block0[4], block0[5]])
    elif generation.key in ("SI6", "SI6*"):
        raw4 = _record(block0, 10, 4)
    else:
        raw4 = _record(block0, 24, 4)

    number, found = decode_card_number(raw4)
    if found.key != generation.key:
        raise CardError(
            "la puce lue est de type %s (%d), pas %s"
            % (found.label, number, generation.label))

    readout = CardReadout(
        number=number,
        generation=generation,
        clear=None,
        check=None,
        start=None,
        finish=None,
        punches=[],
        siac=None,
        issues=[],
        blocks=dict(blocks),
        insert_raw=bytes(insert_raw[:4]) if insert_raw else None,
        series=(
            block0[24] if generation.series is not None else None),
    )

    if generation.key == "SI5":
        _fill_si5(readout, block0, readout.issues)
    elif generation.key in ("SI6", "SI6*"):
        _fill_si6(readout, block0, readout.blocks, readout.issues)
    elif generation.key == "SI8":
        _fill_modern(
            readout, block0, readout.blocks, (0, 1), 136, readout.issues)
    elif generation.key == "SI9":
        _fill_modern(
            readout, block0, readout.blocks, (0, 1), 56, readout.issues)
    elif generation.key == "pCard":
        _fill_modern(
            readout, block0, readout.blocks, (0, 1), 176, readout.issues)
    elif generation.key in ("SI10", "SI11"):
        _fill_modern(
            readout, block0, readout.blocks, (4, 5, 6, 7), 0,
            readout.issues)
    elif generation.key == "SIAC":
        _fill_modern(
            readout, block0, readout.blocks, (4, 5, 6, 7), 0,
            readout.issues)
        _fill_siac(readout, readout.blocks, readout.issues)
    elif generation.key == "tCard":
        _fill_modern(
            readout, block0, readout.blocks, (0, 1), 56, readout.issues,
            decoder=_tcard_punch, record_len=8)
    else:
        raise CardError(
            "génération de puce non prise en charge : %s"
            % generation.label)

    _fill_holder(readout, block0, readout.blocks, readout.issues)

    if readout.insert_raw and generation.series is not None:
        series = readout.insert_raw[0]
        if series != generation.series:
            readout.issues.append(
                "l'octet de série 0x%02X de la trame d'insertion ne "
                "correspond pas à %s (0x%02X attendu)"
                % (series, generation.label, generation.series))

    return readout
