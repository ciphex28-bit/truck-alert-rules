"""Navarra general freight, section C.1 and Annex II only."""

import re
from datetime import date

from pipeline.schema import BundleRestriction

_WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_DAY = r"\w+ \d{1,2} de \w+"
_TIME = r"(?:[01]\d|2[0-3]):[0-5]\d"
_WINDOW = re.compile(
    rf"[–-] Desde las ({_TIME})(?: horas del ({_DAY}),)? hasta las ({_TIME}|24:00) horas del ({_DAY})\."
)
_KM = r"(\d+(?:[.,]\d+)?)(?: \([^()]*\))?"
_ROAD = re.compile(
    rf"● La carretera (NA?-\d{{3,4}}), (?:entre el P\.k\. {_KM} y el P\.k\. {_KM},? |en su totalidad, )?en ambos sentidos\."
)


def _day(text: str, year: int, months: dict[str, int]) -> date:
    weekday, day, _, month = text.split()
    value = date(year, months[month], int(day))
    if _WEEKDAYS[value.weekday()] != weekday:
        raise ValueError(f"Navarra: weekday mismatch for {text}")
    return value


def parse_navarra(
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
    last = lines.index("ANEXO III", first + 1)
    if (
        lines[first + 1] != "Mercancías en general"
        or "más de 7.500 kg de MMA o MMC" not in lines[first + 2]
        or "Navarra" not in lines[first + 2]
    ):
        raise ValueError("Navarra: unrecognized Annex II scope")
    records = []
    event = ""
    window = None
    pending = False
    for line in lines[first + 3 : last]:
        if line.endswith(":"):
            if pending:
                raise ValueError("Navarra: window without roads")
            event = line[:-1]
            window = None
            continue
        match = _WINDOW.fullmatch(line)
        if match:
            if pending or not event:
                raise ValueError("Navarra: incomplete event")
            begin, first_day, finish, last_day = match.groups()
            start = _day(first_day or last_day, year, months)
            end = _day(last_day, year, months)
            if (end, finish) <= (start, begin):
                raise ValueError("Navarra: invalid interval")
            window = line
            pending = True
            continue
        road_match = _ROAD.fullmatch(line)
        if not road_match or not window:
            raise ValueError(f"Navarra: unrecognized Annex II entry: {line[:64]}")
        road, km1, km2 = road_match.groups()
        if not km1 and not road.startswith("NA-"):
            raise ValueError("Navarra: expected regional road or kilometer range")
        pending = False
        records.append(
            BundleRestriction(
                id=f"es_navarra_{act}_{start}_{begin}_{road}_{km1 or 'all'}_{km2 or 'all'}",
                sourceId="boe",
                country="ES",
                region="Navarra",
                roadNumber=road,
                kmStart=km1 or "-",
                kmEnd=km2 or "-",
                direction="Ambos sentidos",
                dateIso=start.isoformat(),
                endDateIso=end.isoformat(),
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
                reason=event,
                summaryRo=f"{road} · {event} · {start} {begin} – {end} {finish}",
                originalTextVerbatim=f"{event}:\n{window}\n{line}",
                exemptions="Navarra · Anexo IV",
                trailerConditions="MMA / MMC > 7.500 kg",
                appliesToNetwork=False,
                applicableRegions=["Navarra"],
                isAutonomousZone=True,
                actIdentifier=act,
                baseActId=act,
                modificationActId="",
                legalReference=f"{act} · C.1 · Anexo II",
                licenseName=license_name,
                licenseUrl=license_url,
                attribution=attribution,
                documentUrl=f"https://www.boe.es/buscar/doc.php?id={act}",
                documentLocation="Anexo II",
                documentVersion=act,
                publishedAtIso=published,
                modifiedAtIso="",
                lastVerifiedAtIso=now,
                validFromIso=f"{year}-01-01",
                validUntilIso=f"{year}-12-31",
                recurrenceRule="",
                sourceLanguage="es",
                coverageLimitation="Navarra · C.1 · Anexo II",
            )
        )
    if pending or not records or len({r.id for r in records}) != len(records):
        raise ValueError("Navarra: empty, incomplete or duplicate Annex II")
    return records
