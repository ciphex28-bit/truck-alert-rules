"""Germany (DE) official XML ZIP collectors: StVO § 30 & Ferienreiseverordnung (BMJ)."""

from __future__ import annotations

import re

from pipeline.collectors import CollectorOutput
from pipeline.holidays import all_days_of_year, german_stvo30_holidays, german_summer_saturdays
from pipeline.http_security import SafeHttpClient, extract_primary_xml_from_zip, parse_xml_safe
from pipeline.schema import BundleRestriction, BundleSourceStatus

STVO_XML_ZIP_URL = "https://www.gesetze-im-internet.de/stvo_2013/xml.zip"
STVO_DOC_URL = "https://www.gesetze-im-internet.de/stvo_2013/__30.html"
FERREISEV_XML_ZIP_URL = "https://www.gesetze-im-internet.de/ferreisev_1985/xml.zip"
FERREISEV_DOC_URL = "https://www.gesetze-im-internet.de/ferreisev_1985/BJNR007740985.html"

LICENSE_NAME_DE = "Amtliches Werk (§ 5 Abs. 1 UrhG — Public Domain)"
LICENSE_URL_DE = "https://www.gesetze-im-internet.de/urhg/__5.html"
ATTRIBUTION_DE = "Bundesministerium der Justiz / Bundesamt für Justiz — gesetze-im-internet.de (§ 5 Abs. 1 UrhG)"
TRAILER_RULE_DE = (
    "Camioane > 7.500 kg zGM, precum și ORICE camion cu remorcă în scop comercial "
    "(Anhänger hinter Lkw, indiferent de masă)."
)
EXEMPTIONS_STVO_DE = (
    "Transport combinat feroviar/portuar (≤200 km / ≤150 km), lapte proaspăt, carne/pește proaspăt, "
    "fructe și legume perisabile (StVO § 30 Abs. 3)."
)

_ROAD_CODE_RE = re.compile(r"\b(A)\s*(\d{1,3})\b")


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1]


def parse_stvo_xml(xml_bytes: bytes) -> dict[str, object]:
    """Parse BMJ gii-norm XML for StVO § 30."""
    root = parse_xml_safe(xml_bytes, allow_bmj_dtd=True)
    enactment = ""
    stand = ""
    section30_text = ""

    for norm in root.iter():
        if _local_tag(norm.tag) != "norm":
            continue
        enbez = ""
        body_parts: list[str] = []
        for elem in norm.iter():
            lt = _local_tag(elem.tag)
            txt = (elem.text or "").strip()
            if not txt:
                continue
            if lt == "ausfertigung-datum" and not enactment:
                enactment = txt
            elif lt == "standkommentar" and not stand:
                stand = txt
            elif lt == "enbez":
                enbez = re.sub(r"\s+", " ", txt)
            elif lt in {"P", "DD", "DT", "Title", "entry", "Content"}:
                body_parts.append(txt)
        body = re.sub(r"\s+", " ", " ".join(body_parts)).strip()
        if enbez in {"§ 30", "§30"} or (not enbez and not section30_text and "§ 30" in body and "sonntagen" in body.lower()):
            section30_text = body

    low = section30_text.lower()
    return {
        "has_75t": bool(re.search(r"7[,.]5\s*t", low)),
        "has_0_22": ("0 bis 22 uhr" in low) or ("0.00 bis 22.00" in low),
        "has_trailer": ("anhänger" in low) or ("anhaenger" in low),
        "has_regional": all(k in low for k in ("fronleichnam", "reformationstag", "allerheiligen")),
        "enactment": enactment,
        "stand": stand,
        "verbatim": section30_text[:1000],
    }


def collect_de_stvo(
    client: SafeHttpClient,
    target_year: int,
    now_iso: str,
    *,
    include_next_year_january: bool = False,
) -> CollectorOutput:
    try:
        fetch = client.get_bytes(STVO_XML_ZIP_URL)
        xml_bytes = extract_primary_xml_from_zip(fetch.body)
        parsed = parse_stvo_xml(xml_bytes)
        if not (parsed["has_75t"] and parsed["has_0_22"] and parsed["has_trailer"]):
            raise ValueError("StVO § 30 XML missing required statutory clauses (>7.5 t, 0-22 Uhr, Anhänger)")
        records = build_de_stvo_records(parsed, target_year, now_iso)
        months = [f"{target_year}-{m:02d}" for m in range(1, 13)]
        covered_period = f"DE StVO § 30 ({target_year})"
        if include_next_year_january:
            next_year = target_year + 1
            jan_prefix = f"{next_year}-01"
            early_next = [r for r in build_de_stvo_records(parsed, next_year, now_iso) if r.dateIso.startswith(jan_prefix)]
            if early_next:
                records.extend(early_next)
                months.append(jan_prefix)
                covered_period = f"DE StVO § 30 ({target_year}–{jan_prefix})"
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="de_stvo_30",
                country="DE",
                displayName="DE StVO § 30 (XML oficial BMJ)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=STVO_DOC_URL,
                licenseName=LICENSE_NAME_DE,
                attribution=ATTRIBUTION_DE,
                coveredPeriod=covered_period,
                coveredMonths=months,
                limitation="Sărbătorile regionale (Fronleichnam, Reformationstag, Allerheiligen) se aplică exclusiv în landurile din StVO § 30 Abs. 4.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="de_stvo_30",
                country="DE",
                displayName="DE StVO § 30 (XML oficial BMJ)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=STVO_DOC_URL,
                licenseName=LICENSE_NAME_DE,
                attribution=ATTRIBUTION_DE,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )


def build_de_stvo_records(parsed: dict[str, object], year: int, now_iso: str) -> list[BundleRestriction]:
    published = str(parsed.get("enactment") or f"{year}-01-01")
    stand = str(parsed.get("stand") or f"StVO-{year}")
    verbatim = str(parsed.get("verbatim") or "")
    holidays_by_date = {h.day: h for h in german_stvo30_holidays(year)}
    records: list[BundleRestriction] = []

    for d in all_days_of_year(year):
        holiday = holidays_by_date.get(d)
        is_sunday = d.weekday() == 6
        if not is_sunday and holiday is None:
            continue
        is_national = True if is_sunday else holiday.is_national  # type: ignore[union-attr]
        regions = ["Toate landurile (DE)"] if is_national else list(holiday.applicable_regions)  # type: ignore[union-attr]
        reason = (
            f"Duminică + {holiday.name_ro} (StVO § 30)"
            if (is_sunday and holiday)
            else ("Duminică — Sonntagsfahrverbot (StVO § 30)" if is_sunday else f"Sărbătoare legală — {holiday.name_ro}")  # type: ignore[union-attr]
        )
        summary = (
            f"Interdicție legală Germania (StVO § 30) 00:00–22:00 pentru camioane > 7,5 t zGM și camioane cu remorcă."
            if is_national
            else f"Interdicție regională Germania ({', '.join(regions)}) 00:00–22:00 — {holiday.name_ro}."  # type: ignore[union-attr]
        )
        d_iso = d.isoformat()
        records.append(
            BundleRestriction(
                id=f"de_stvo30_{d_iso}",
                sourceId="de_stvo_30",
                country="DE",
                region="Germania (Național)" if is_national else f"Germania ({', '.join(regions)})",
                roadNumber="Rețea Germania",
                kmStart="-",
                kmEnd="-",
                direction="Ambele sensuri",
                dateIso=d_iso,
                endDateIso=d_iso,
                timeStart="00:00",
                timeEnd="22:00",
                timeZoneId="Europe/Berlin",
                category="LEGAL_BAN",
                closureScope="UNKNOWN",
                severity="FULL_BAN",
                vehicleCategory="OVER_7_5_T",
                massBasis="MAX_AUTHORIZED_MASS",
                thresholdOperator="STRICTLY_GREATER",
                thresholdKg=7500,
                reason=reason,
                summaryRo=summary,
                originalTextVerbatim=verbatim,
                exemptions=EXEMPTIONS_STVO_DE,
                trailerConditions=TRAILER_RULE_DE,
                appliesToNetwork=True,
                applicableRegions=regions,
                isAutonomousZone=not is_national,
                actIdentifier="StVO 2013 § 30",
                baseActId="StVO 2013",
                modificationActId=stand,
                legalReference="StVO § 30 Abs. 3 & 4",
                licenseName=LICENSE_NAME_DE,
                licenseUrl=LICENSE_URL_DE,
                attribution=ATTRIBUTION_DE,
                documentUrl=STVO_DOC_URL,
                documentLocation="§ 30 Abs. 3 & 4",
                documentVersion=stand,
                publishedAtIso=published,
                modifiedAtIso=stand,
                lastVerifiedAtIso=now_iso,
                validFromIso=f"{year}-01-01",
                validUntilIso=f"{year}-12-31",
                recurrenceRule="Duminici și sărbători legale (00:00–22:00)",
                sourceLanguage="de",
                coverageLimitation="Sărbătorile regionale se aplică exclusiv în landurile enumerate în StVO § 30 Abs. 4.",
            )
        )
    return records


def parse_ferienreise_xml(xml_bytes: bytes) -> dict[str, object]:
    """Parse BMJ gii-norm XML for Ferienreiseverordnung § 1 (A* and B* segments)."""
    root = parse_xml_safe(xml_bytes, allow_bmj_dtd=True)
    enactment = ""
    stand = ""
    section1_parts: list[str] = []
    segments: dict[str, list[str]] = {}

    for norm in root.iter():
        if _local_tag(norm.tag) != "norm":
            continue
        enbez = ""
        for elem in norm.iter():
            lt = _local_tag(elem.tag)
            txt = (elem.text or "").strip()
            if lt == "ausfertigung-datum" and txt and not enactment:
                enactment = txt
            elif lt == "standkommentar" and txt and not stand:
                stand = txt
            elif lt == "enbez" and txt:
                enbez = re.sub(r"\s+", " ", txt)

        if enbez not in {"§ 1", "§1"}:
            continue

        for elem in norm.iter():
            lt = _local_tag(elem.tag)
            if lt == "row":
                cells = [
                    re.sub(r"\s+", " ", "".join(e.itertext())).strip()
                    for e in elem
                    if _local_tag(e.tag) == "entry"
                ]
                cells = [c for c in cells if c]
                if len(cells) >= 2:
                    road_idx = -1
                    m = None
                    for idx in range(min(2, len(cells))):
                        cand = _ROAD_CODE_RE.search(cells[idx])
                        if cand:
                            road_idx = idx
                            m = cand
                            break
                    if m and road_idx + 1 < len(cells):
                        road = f"{m.group(1)}{m.group(2)}"
                        desc = " • ".join(cells[road_idx + 1 :]).strip()
                        if desc:
                            segments.setdefault(road, []).append(desc)
            elif lt in {"P", "entry"}:
                txt = re.sub(r"\s+", " ", "".join(elem.itertext())).strip()
                if txt:
                    section1_parts.append(txt)

    full = re.sub(r"\s+", " ", " ".join(section1_parts)).strip()
    low = full.lower()
    return {
        "has_period": ("1. juli" in low) and ("31. august" in low),
        "has_hours": any(h in low for h in ("7.00 uhr bis 20.00 uhr", "7 uhr bis 20 uhr", "7.00 bis 20.00")),
        "enactment": enactment,
        "stand": stand,
        "segments": {k: " | ".join(dict.fromkeys(v)) for k, v in sorted(segments.items())},
        "verbatim": full[:1000],
    }


def collect_de_ferienreise(client: SafeHttpClient, target_year: int, now_iso: str) -> CollectorOutput:
    try:
        fetch = client.get_bytes(FERREISEV_XML_ZIP_URL)
        xml_bytes = extract_primary_xml_from_zip(fetch.body)
        parsed = parse_ferienreise_xml(xml_bytes)
        segs: dict[str, str] = parsed["segments"]  # type: ignore[assignment]
        if not (parsed["has_period"] and parsed["has_hours"] and segs):
            raise ValueError("FerReiseV XML missing required summer period, hours, or road segments")
        records = build_de_ferienreise_records(parsed, target_year, now_iso)
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="de_ferienreise",
                country="DE",
                displayName="DE Ferienreiseverordnung (XML oficial BMJ)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=FERREISEV_DOC_URL,
                licenseName=LICENSE_NAME_DE,
                attribution=ATTRIBUTION_DE,
                coveredPeriod=f"DE FerReiseV ({target_year}-07..08)",
                coveredMonths=[f"{target_year}-07", f"{target_year}-08"],
                limitation="Se aplică exclusiv sâmbetele 1 iulie – 31 august (07:00–20:00) pe tronsoanele A* și B* din FerReiseV § 1.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="de_ferienreise",
                country="DE",
                displayName="DE Ferienreiseverordnung (XML oficial BMJ)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=FERREISEV_DOC_URL,
                licenseName=LICENSE_NAME_DE,
                attribution=ATTRIBUTION_DE,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )


def build_de_ferienreise_records(parsed: dict[str, object], year: int, now_iso: str) -> list[BundleRestriction]:
    published = str(parsed.get("enactment") or f"{year}-01-01")
    stand = str(parsed.get("stand") or f"FerReiseV-{year}")
    segs: dict[str, str] = parsed["segments"]  # type: ignore[assignment]
    records: list[BundleRestriction] = []
    saturdays = german_summer_saturdays(year)

    for sat in saturdays:
        d_iso = sat.isoformat()
        for road, seg_de in segs.items():
            records.append(
                BundleRestriction(
                    id=f"de_ferien_{road}_{d_iso}",
                    sourceId="de_ferienreise",
                    country="DE",
                    region="Germania (Ferienreiseverordnung)",
                    roadNumber=road,
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d_iso,
                    endDateIso=d_iso,
                    timeStart="07:00",
                    timeEnd="20:00",
                    timeZoneId="Europe/Berlin",
                    category="SEASONAL_BAN",
                    closureScope="UNKNOWN",
                    severity="WINDOW_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason="Sâmbătă de vară — Ferienreiseverordnung (07:00–20:00)",
                    summaryRo=f"Interdicție estivală Germania pe {road} (07:00–20:00): {seg_de[:180]}",
                    originalTextVerbatim=f"FerReiseV § 1 ({road}): {seg_de[:700]}",
                    exemptions="Derogări conform FerReiseV § 3 (transport combinat, alimente perisabile).",
                    trailerConditions=TRAILER_RULE_DE,
                    appliesToNetwork=False,
                    applicableRegions=["Germania"],
                    isAutonomousZone=False,
                    actIdentifier="FerReiseV 1985 § 1",
                    baseActId="FerReiseV 1985",
                    modificationActId=stand,
                    legalReference="Ferienreiseverordnung § 1 Abs. 2 & 3",
                    licenseName=LICENSE_NAME_DE,
                    licenseUrl=LICENSE_URL_DE,
                    attribution=ATTRIBUTION_DE,
                    documentUrl=FERREISEV_DOC_URL,
                    documentLocation=f"§ 1 ({road})",
                    documentVersion=stand,
                    publishedAtIso=published,
                    modifiedAtIso=stand,
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-07-01",
                    validUntilIso=f"{year}-12-31",
                    recurrenceRule="Sâmbete 1 iulie – 31 august (07:00–20:00)",
                    sourceLanguage="de",
                    coverageLimitation="Se aplică doar pe tronsoanele listate oficial în FerReiseV § 1.",
                )
            )
    return records
