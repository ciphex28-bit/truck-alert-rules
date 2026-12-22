"""SCT Annex A, general freight only. Keep the two A-2 columns distinct."""

import html
import re
from collections import defaultdict
from datetime import date, timedelta

from pipeline.schema import BundleRestriction

# This layout and the holiday calendar are specific to ISP/300 and ISP/1933.
COLUMNS = [
    "AP-7",
    "A-2",
    "AP-2",
    "A-7",
    "C-31",
    "C-32",
    "B-23",
    "A-2",
    "C-58",
    "B-24",
    "C-33",
    "C-16",
    "N-II",
    "C-35",
    "C-63",
    "GI-681",
    "GI-682",
    "N-145",
    "C-14",
    "N-260",
    "C-35*",
]
WINDOWS = {"M": ("10:00", "14:00"), "T": ("17:00", "22:00"), "D": ("10:00", "22:00")}


def _rows(table: str):
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.DOTALL):
        cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.DOTALL)
        # Empty cells are meaningful. Filtering them shifts bans to other roads.
        yield [" ".join(html.unescape(re.sub("<[^>]+>", "", c)).split()) for c in cells]


def _dates(label: str, year: int) -> list[date]:
    days = [date(year, int(m), int(d)) for d, m in re.findall(r"(\d{1,2})/(\d{2})", label)]
    if len(days) == 1:
        return days
    if not label.startswith(("Sábados", "Domingos")) or len(days) not in (0, 2, 4):
        raise ValueError(f"Unknown SCT calendar row: {label}")
    if not days:
        days = [date(year, 1, 1), date(year, 12, 31)]
    # Only holidays in the winter ranges after the act takes effect.
    # https://treball.gencat.cat/ca/ambits/relacions_laborals/ci/calendari_laboral/calendari-festes-2026/
    holidays = {date(year, 12, day) for day in (8, 25, 26)} if "festivos" in label else set()
    weekday = 5 if label.startswith("Sábados") else 6
    result = []
    for start, end in zip(days[::2], days[1::2], strict=True):
        day = start
        while day <= end:
            if day.weekday() == weekday or day in holidays:
                result.append(day)
            day += timedelta(days=1)
    return result


def _window(code, label, road, start, end):
    direction = "Ambos sentidos"
    if code == "***" and road == "AP-7":
        return "84", "149", "09:00", "17:00", direction
    if road == "C-35*" and code == "6 a 20 h":
        return "28", "32", "06:00", "20:00", direction
    if code == "T (B)**" and road == "AP-7":
        start, end, code = "84,5", "210", "T (B)"
    if "*****" in label and road == "AP-7":
        start, end = "265", "344"
    match = re.fullmatch(r"([MTD])(?: \(([BL])\))?", code)
    if not match:
        raise ValueError(f"Unknown SCT restriction: {road} {code}")
    if match[2]:
        direction = {"B": "Barcelona", "L": "Lleida"}[match[2]]
    return start, end, *WINDOWS[match[1]], direction


def parse_annex(
    base: str,
    amendment: str,
    year: int,
    now: str,
    act: str,
    change: str,
    license_name: str,
    license_url: str,
    credit: str,
) -> list[BundleRestriction]:
    if act != f"BOE-A-{year}-6095" or change not in base or "ISP/300/" not in base:
        raise ValueError("Unexpected Catalan resolution or amendment")
    legend = " ".join(html.unescape(amendment).split())
    if not all(
        token in legend
        for token in (
            "ISP/1933/",
            "M de 10 a 14 horas",
            "T de 17 a 22 horas",
            "D de 10 a 22 horas",
            "**** Restricciones D, para conjuntos euromodulares",
        )
    ):
        raise ValueError("Unverified SCT Annex A legend")
    annex = re.search(r">ANEXO A</h5>(.*?)>ANEXO B</h5>", base, re.DOTALL)
    if not annex:
        raise ValueError("Missing SCT Annex A")
    roads, matrix = re.findall(r"<table\b[^>]*>(.*?)</table>", annex[1], re.DOTALL)
    segments = defaultdict(list)
    for row in list(_rows(roads))[1:]:
        road, start, _, end, _, _ = row[-6:]
        if not all(re.fullmatch(r"\d+(?:,\d+)?", km) for km in (start, end)):
            raise ValueError("Invalid SCT kilometer")
        segments[road].append((start, end))
    if len(segments["A-2"]) != 2 or len(segments["C-32"]) != 2:
        raise ValueError("Missing SCT segments")
    rows = list(_rows(matrix.split("<tfoot>")[0]))
    if rows[1][1:] != COLUMNS:
        raise ValueError("Unexpected SCT matrix columns")
    records = []
    seen = set()
    effective = date(year, 2, 19)
    for row in rows[2:]:
        if len(row) not in (len(COLUMNS) + 1, len(COLUMNS) + 2):
            raise ValueError("Invalid SCT row width")
        label = row[-len(COLUMNS) - 1]
        dates = _dates(label, year)
        for index, code in enumerate(row[-len(COLUMNS) :]):
            if not code or code == "T ****":  # Euro-modular combinations only.
                continue
            column = COLUMNS[index]
            road = column.rstrip("*")
            spans = segments[road]
            if column == "A-2":
                spans = [spans[0 if index == 1 else 1]]
            if not spans:
                raise ValueError(f"Missing SCT segment for {road}")
            for km1, km2 in spans:
                start, end, begin, finish, direction = _window(code, label, column, km1, km2)
                for day in dates:
                    if day < effective:
                        continue
                    iso = day.isoformat()
                    key = (iso, road, start, end, begin, finish, direction)
                    if key in seen:
                        continue  # An explicit holiday can also fall on a recurring Sunday.
                    seen.add(key)
                    amended = day >= date(year, 6, 26)
                    records.append(
                        BundleRestriction(
                            id=f"es_sct_{act}_" + "_".join(key),
                            sourceId="boe",
                            country="ES",
                            region="Catalonia (SCT)",
                            roadNumber=road,
                            kmStart=start,
                            kmEnd=end,
                            direction=direction,
                            dateIso=iso,
                            endDateIso=iso,
                            timeStart=begin,
                            timeEnd=finish,
                            timeZoneId="Europe/Madrid",
                            category="LEGAL_BAN",
                            closureScope="UNKNOWN",
                            severity="WINDOW_BAN",
                            vehicleCategory="OVER_7_5_T",
                            massBasis="MAX_AUTHORIZED_MASS",
                            thresholdOperator="STRICTLY_GREATER",
                            thresholdKg=7500,
                            reason="SCT · Anexo A",
                            summaryRo=f"{road} km {start}–{end}, {begin}–{finish} · {direction}",
                            originalTextVerbatim=f"{label} | {column} | {code}",
                            exemptions="SCT · Anexo B",
                            trailerConditions="MMA / MMC > 7.500 kg",
                            appliesToNetwork=False,
                            applicableRegions=["Catalonia (SCT)"],
                            isAutonomousZone=True,
                            actIdentifier=act,
                            baseActId=act,
                            modificationActId=change if amended else "",
                            legalReference=f"{act} §1.1 · Anexo A",
                            licenseName=license_name,
                            licenseUrl=license_url,
                            attribution=credit,
                            documentUrl=f"https://www.boe.es/buscar/doc.php?id={act}",
                            documentLocation="Anexo A",
                            documentVersion=change if amended else act,
                            publishedAtIso=f"{year}-03-16",
                            modifiedAtIso=f"{year}-08-01" if amended else "",
                            lastVerifiedAtIso=now,
                            validFromIso=effective.isoformat(),
                            validUntilIso=f"{year}-12-31",
                            recurrenceRule=label,
                            sourceLanguage="es",
                            coverageLimitation="SCT · §1.1, Anexo A",
                        )
                    )
    if not records or len({r.id for r in records}) != len(records):
        raise ValueError("Empty or duplicate SCT calendar")
    return records
