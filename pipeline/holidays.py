"""Deterministic European public holiday and seasonal calendar calculator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class PublicHoliday:
    day: date
    name_original: str
    name_ro: str
    is_national: bool = True
    applicable_regions: tuple[str, ...] = ()


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm (Computus) for Western Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def all_days_of_year(year: int) -> list[date]:
    cur = date(year, 1, 1)
    end = date(year, 12, 31)
    out: list[date] = []
    while cur <= end:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def german_stvo30_holidays(year: int) -> list[PublicHoliday]:
    easter = easter_sunday(year)
    return [
        PublicHoliday(date(year, 1, 1), "Neujahr", "Anul Nou"),
        PublicHoliday(easter - timedelta(days=2), "Karfreitag", "Vinerea Mare"),
        PublicHoliday(easter + timedelta(days=1), "Ostermontag", "Lunea Paștelui"),
        PublicHoliday(date(year, 5, 1), "Tag der Arbeit", "Ziua Muncii"),
        PublicHoliday(easter + timedelta(days=39), "Christi Himmelfahrt", "Înălțarea Domnului"),
        PublicHoliday(easter + timedelta(days=50), "Pfingstmontag", "Lunea Rusaliilor"),
        PublicHoliday(
            easter + timedelta(days=60),
            "Fronleichnam",
            "Fronleichnam (BW, BY, HE, NW, RP, SL)",
            is_national=False,
            applicable_regions=("BW", "BY", "HE", "NW", "RP", "SL"),
        ),
        PublicHoliday(date(year, 10, 3), "Tag der Deutschen Einheit", "Ziua Unității Germane"),
        PublicHoliday(
            date(year, 10, 31),
            "Reformationstag",
            "Ziua Reformei (BB, HB, HH, MV, NI, SN, ST, SH, TH)",
            is_national=False,
            applicable_regions=("BB", "HB", "HH", "MV", "NI", "SN", "ST", "SH", "TH"),
        ),
        PublicHoliday(
            date(year, 11, 1),
            "Allerheiligen",
            "Ziua Tuturor Sfinților (BW, BY, NW, RP, SL)",
            is_national=False,
            applicable_regions=("BW", "BY", "NW", "RP", "SL"),
        ),
        PublicHoliday(date(year, 12, 25), "1. Weihnachtstag", "Crăciun (Ziua 1)"),
        PublicHoliday(date(year, 12, 26), "2. Weihnachtstag", "Crăciun (Ziua 2)"),
    ]


def german_summer_saturdays(year: int) -> list[date]:
    cur = date(year, 7, 1)
    end = date(year, 8, 31)
    out: list[date] = []
    while cur <= end:
        if cur.weekday() == 5:  # Saturday
            out.append(cur)
        cur += timedelta(days=1)
    return out


def french_public_holidays(year: int) -> list[PublicHoliday]:
    easter = easter_sunday(year)
    return [
        PublicHoliday(date(year, 1, 1), "Jour de l'an", "Anul Nou"),
        PublicHoliday(easter + timedelta(days=1), "Lundi de Pâques", "Lunea Paștelui"),
        PublicHoliday(date(year, 5, 1), "Fête du Travail", "Ziua Muncii"),
        PublicHoliday(date(year, 5, 8), "Victoire 1945", "Ziua Victoriei 1945"),
        PublicHoliday(easter + timedelta(days=39), "Ascension", "Înălțarea Domnului"),
        PublicHoliday(easter + timedelta(days=50), "Lundi de Pentecôte", "Lunea Rusaliilor"),
        PublicHoliday(date(year, 7, 14), "Fête nationale", "Ziua Națională a Franței"),
        PublicHoliday(date(year, 8, 15), "Assomption", "Adormirea Maicii Domnului"),
        PublicHoliday(date(year, 11, 1), "Toussaint", "Ziua Tuturor Sfinților"),
        PublicHoliday(date(year, 11, 11), "Armistice 1918", "Armistițiul 1918"),
        PublicHoliday(date(year, 12, 25), "Noël", "Crăciun"),
    ]


def czech_public_holidays(year: int) -> list[PublicHoliday]:
    easter = easter_sunday(year)
    return [
        PublicHoliday(date(year, 1, 1), "Nový rok", "Anul Nou"),
        PublicHoliday(easter - timedelta(days=2), "Velký pátek", "Vinerea Mare"),
        PublicHoliday(easter + timedelta(days=1), "Velikonoční pondělí", "Lunea Paștelui"),
        PublicHoliday(date(year, 5, 1), "Svátek práce", "Ziua Muncii"),
        PublicHoliday(date(year, 5, 8), "Den vítězství", "Ziua Victoriei"),
        PublicHoliday(date(year, 7, 5), "Den slovanských věrozvěstů Cyrila a Metoděje", "Sf. Chiril și Metodiu"),
        PublicHoliday(date(year, 7, 6), "Den upálení mistra Jana Husa", "Ziua Jan Hus"),
        PublicHoliday(date(year, 9, 28), "Den české státnosti", "Ziua Statalității Cehe"),
        PublicHoliday(date(year, 10, 28), "Den vzniku samostatného československého státu", "Ziua Republicii"),
        PublicHoliday(date(year, 11, 17), "Den boje za svobodu a demokracii", "Ziua Libertății și Democrației"),
        PublicHoliday(date(year, 12, 24), "Štědrý den", "Ajunul Crăciunului"),
        PublicHoliday(date(year, 12, 25), "1. svátek vánoční", "Crăciun (Ziua 1)"),
        PublicHoliday(date(year, 12, 26), "2. svátek vánoční", "Crăciun (Ziua 2)"),
    ]


def slovenian_public_holidays(year: int) -> list[PublicHoliday]:
    easter = easter_sunday(year)
    return [
        PublicHoliday(date(year, 1, 1), "Novo leto", "Anul Nou (Ziua 1)"),
        PublicHoliday(date(year, 1, 2), "Novo leto", "Anul Nou (Ziua 2)"),
        PublicHoliday(date(year, 2, 8), "Prešernov dan", "Ziua Culturii Slovene"),
        PublicHoliday(easter + timedelta(days=1), "Velikonočni ponedeljek", "Lunea Paștelui"),
        PublicHoliday(date(year, 4, 27), "Dan upora proti okupatorju", "Ziua Rezistenței"),
        PublicHoliday(date(year, 5, 1), "Praznik dela", "Ziua Muncii (Ziua 1)"),
        PublicHoliday(date(year, 5, 2), "Praznik dela", "Ziua Muncii (Ziua 2)"),
        PublicHoliday(date(year, 6, 25), "Dan državnosti", "Ziua Statalității"),
        PublicHoliday(date(year, 8, 15), "Marijino vnebovzetje", "Adormirea Maicii Domnului"),
        PublicHoliday(date(year, 10, 31), "Dan reformacije", "Ziua Reformei"),
        PublicHoliday(date(year, 11, 1), "Dan spomina na mrtve", "Ziua Tuturor Sfinților"),
        PublicHoliday(date(year, 12, 25), "Božič", "Crăciun"),
        PublicHoliday(date(year, 12, 26), "Dan samostojnosti in enotnosti", "Ziua Independenței și Unității"),
    ]
