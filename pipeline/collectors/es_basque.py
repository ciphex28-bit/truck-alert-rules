"""Euskadi, Annex II.1 and II.2 points 1–5, general freight over 7,500 kg."""

import re
from collections import defaultdict
from datetime import date, timedelta

from pipeline.schema import BundleRestriction

_DATES = re.compile(r"(\d{1,2}(?:(?:, | y )\d{1,2})*),? de ([a-z]+)(?: de (\d{4}))?")
_HOUR = r"(?:[01]\d|2[0-3]):[0-5]\d"
_SPECIFIC = re.compile(
    rf"(?:([1-5])\. )?Desde (?:las )?({_HOUR}) hasta (?:las )?({_HOUR}) horas los siguientes días: (.+)\."
)


def _dates(text: str, year: int, months: dict[str, int]) -> list[date]:
    days = []
    pos = 0
    for match in _DATES.finditer(text):
        if text[pos : match.start()] not in ((", ", " y ", ", y ") if pos else ("",)):
            raise ValueError(f"Unparsed Basque date list: {text}")
        for day in re.findall(r"\d+", match[1]):
            days.append(date(int(match[3] or year), months[match[2]], int(day)))
        pos = match.end()
    if not days or pos != len(text):
        raise ValueError(f"Invalid Basque dates: {text}")
    return days


def _km(cell: str) -> str:
    number = re.fullmatch(r"(\d+(?:,\d+)?)(?:\.(?: .*)?| .*)?", cell)
    if not number:
        raise ValueError(f"Unknown kilometer: {cell}")
    return number[1]


def _tables(lines: list[str]):
    headings = []
    rows = []
    for line in lines:
        if line.startswith("Vía |"):
            if not headings or rows:
                raise ValueError("Unexpected Basque table header")
            continue
        if "|" in line:
            rows.append(line)
        else:
            if rows:
                yield headings, rows
                headings, rows = [], []
            headings.append(line)
    if rows:
        yield headings, rows


def parse_basque(
    lines: list[str],
    year: int,
    now: str,
    act: str,
    published: str,
    months: dict[str, int],
    license_name: str,
    license_url: str,
    attribution: str,
) -> list[BundleRestriction]:
    first = lines.index("ANEXO II")
    annex = lines[first + 1 : lines.index("ANEXO III", first + 1)]
    if not any("más de 7.500 Kg. de MMA" in line for line in annex[:3]):
        raise ValueError("Unknown CAPV vehicle threshold")
    # Point 6 is cross-border only; it must not become a general domestic ban.
    stop = next((i for i, s in enumerate(annex) if s.startswith("6. Desde ")), None)
    if stop is None or not any("transfronterizo" in s for s in annex[stop:]):
        raise ValueError("Unverified CAPV cross-border boundary")
    tables = list(_tables(annex[:stop]))
    if len(tables) != 7:
        raise ValueError("Expected two summer and five event tables")
    period = re.search(r"entre el (.+) al (.+):", " ".join(tables[0][0][:-1]))
    if not period:
        raise ValueError("Missing CAPV summer dates")
    start, end = (_dates(part, year, months)[0] for part in period.groups())
    if not (year == start.year == end.year and start <= end):
        raise ValueError("Invalid CAPV summer period")
    # Regional holidays within this edition's summer period.
    # https://www.euskadi.eus/contenidos/informacion/5907/es_2296/Calendario-laboral-2026.pdf
    holidays = {date(year, 7, 25), date(year, 8, 15)}
    summer = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    by_segment = defaultdict(list)
    for index, (headings, rows) in enumerate(tables):
        windows = []
        if index == 0:
            match = re.search(
                rf"sábados, domingos y festivos desde las ({_HOUR}) horas hasta las ({_HOUR}) horas",
                headings[-1],
            )
            if not match:
                raise ValueError("Missing CAPV morning rule")
            windows = [
                (d, match[1], match[2], headings[-1]) for d in summer if d.weekday() >= 5 or d in holidays
            ]
        elif index == 1:
            if "domingos y festivos en horario vespertino" not in headings[-1]:
                raise ValueError("Missing CAPV evening rule")
        else:
            headings = headings[2:] if index == 2 and headings[0].startswith("2.º Fechas") else headings
            if not headings or not headings[0].startswith(f"{index - 1}. "):
                raise ValueError("Missing CAPV event heading")
            for heading in headings:
                match = _SPECIFIC.fullmatch(heading)
                if not match:
                    raise ValueError(f"Unknown CAPV window: {heading}")
                windows.extend((d, match[2], match[3], heading) for d in _dates(match[4], year, months))
        for row in rows:
            cells = row.split(" | ")
            if len(cells) != (6 if index == 1 else 5) or not re.fullmatch(r"(?:AP|A|N|BI)-\d{1,4}", cells[0]):
                raise ValueError(f"Invalid CAPV segment: {row}")
            road, _, km1, km2, direction = cells[:5]
            if index == 1:
                if not re.fullmatch(rf"{_HOUR}-{_HOUR}", cells[5]):
                    raise ValueError("Invalid CAPV evening time")
                begin, finish = cells[5].split("-")
                windows = [
                    (d, begin, finish, headings[-1]) for d in summer if d.weekday() == 6 or d in holidays
                ]
            for day, begin, finish, heading in windows:
                if begin >= finish:
                    raise ValueError("Invalid CAPV interval")
                by_segment[day, road, _km(km1), _km(km2), direction.rstrip(".")].append(
                    (begin, finish, heading + "\n" + row)
                )

    records = []
    for (day, road, km1, km2, direction), windows in by_segment.items():
        # Merge a summer window contained in a longer event window only on the same directional segment.
        merged = []
        for begin, finish, evidence in sorted(windows):
            if merged and begin <= merged[-1][1]:
                previous, until, text = merged.pop()
                merged.append((previous, max(finish, until), text + "\n" + evidence))
            else:
                merged.append((begin, finish, evidence))
        for begin, finish, text in merged:
            iso = day.isoformat()
            records.append(
                BundleRestriction(
                    id=f"es_capv_{act}_{iso}_{road}_{km1}_{km2}_{direction}_{begin}",
                    sourceId="boe",
                    country="ES",
                    region="Țara Bascilor (Trafikoa)",
                    roadNumber=road,
                    kmStart=km1,
                    kmEnd=km2,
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
                    reason="Trafikoa · Anexo II",
                    summaryRo=f"{road} km {km1}–{km2} · {direction} · {begin}–{finish}",
                    originalTextVerbatim=text,
                    exemptions="CAPV · Anexo IV",
                    trailerConditions="MMA / MMC > 7.500 kg",
                    appliesToNetwork=False,
                    applicableRegions=["Țara Bascilor (Trafikoa)"],
                    isAutonomousZone=True,
                    actIdentifier=act,
                    baseActId=act,
                    modificationActId="",
                    legalReference=f"{act} · 3.1 · Anexo II",
                    licenseName=license_name,
                    licenseUrl=license_url,
                    attribution=attribution,
                    documentUrl=f"https://www.boe.es/buscar/doc.php?id={act}",
                    documentLocation="Anexo II",
                    documentVersion=act,
                    publishedAtIso=published,
                    modifiedAtIso="",
                    lastVerifiedAtIso=now,
                    validFromIso=iso,
                    validUntilIso=max(day, date(year, 12, 31)).isoformat(),
                    recurrenceRule="",
                    sourceLanguage="es",
                    coverageLimitation="CAPV · Anexo II, 1.º + 2.º (1–5)",
                )
            )
    return records
