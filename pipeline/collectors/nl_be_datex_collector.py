"""Netherlands (NL NDW Afsluitingen) and Belgium Flanders (AWV DATEX II v3) full-closure collectors."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pipeline.collectors import CollectorOutput
from pipeline.http_security import SafeHttpClient, decompress_gzip_bounded, parse_xml_safe
from pipeline.schema import BundleRestriction, BundleSourceStatus, is_motorway_code

NL_AFSLUITINGEN_URL = "https://opendata.ndw.nu/tijdelijke_verkeersmaatregelen_afsluitingen.xml.gz"
NL_DOCS_URL = "https://opendata.ndw.nu/"
NL_LICENSE_NAME = "CC0 1.0 Universal (Public Domain — NDW)"
NL_LICENSE_URL = "https://docs.ndw.nu/algemeen/data-gebruiksvoorwaarden/"
NL_ATTRIBUTION = "Nationaal Dataportaal Wegverkeer (NDW) / Rijkswaterstaat — CC0 1.0 (instantaneu de luni)"

BE_VLAANDEREN_URL = "https://www.verkeerscentrum.be/uitwisseling/datex2v3full"
BE_DOCS_URL = "https://www.verkeerscentrum.be/nieuws/verkeerscentrum-breidt-open-data-service-uit-datexii-versie-3"
BE_LICENSE_NAME = "Modellicentie Gratis Hergebruik Vlaanderen v1.0"
BE_LICENSE_URL = "https://www.vlaanderen.be/digitaal-vlaanderen/onze-diensten-en-platformen/open-data/voorwaarden-voor-het-hergebruik-van-overheidsinformatie/modellicentie-gratis-hergebruik"
BE_ATTRIBUTION = "Agentschap Wegen en Verkeer / Vlaams Verkeerscentrum — Modellicentie Gratis Hergebruik Vlaanderen v1.0 (instantaneu de luni, doar Flandra)"

_NL_ROAD_RE = re.compile(r"\b(A\d{1,3})\b", re.IGNORECASE)
_BE_ROAD_RE = re.compile(r"\b([ERA]\d{1,3})\b", re.IGNORECASE)
_REROUTING_TAGS = frozenset(
    {
        "reroutingmanagement",
        "reroutingitinerarydescription",
        "reroutingdescription",
    }
)


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _is_valid_motorway_for_country(country: str, code: str) -> bool:
    upper = code.strip().upper()
    if not is_motorway_code(country, upper):
        return False
    if country.upper() == "NL":
        num_str = upper[1:]
        if not num_str.isdigit():
            return False
        num = int(num_str)
        return (1 <= num <= 79) or (200 <= num <= 348)
    return True


def _extract_motorway_code_from_record(
    rec_el,
    country: str,
    road_regex: re.Pattern[str],
) -> str | None:
    """Extract a verified motorway code from explicit road tags or non-rerouting text values."""
    explicit_candidates: list[str] = []
    value_candidates: list[str] = []

    def _walk(node, in_rerouting: bool) -> None:
        lt = _local(node.tag)
        lt_low = lt.lower()
        next_rerouting = in_rerouting or (lt_low in _REROUTING_TAGS)
        txt = (node.text or "").strip()
        if txt and not next_rerouting:
            if lt in {"roadNumber", "roadName"}:
                explicit_candidates.append(txt)
            elif lt == "value":
                value_candidates.append(txt)
        for child in node:
            _walk(child, next_rerouting)

    _walk(rec_el, False)

    for bucket in (explicit_candidates, value_candidates):
        for text in bucket:
            for match in road_regex.finditer(text):
                candidate = match.group(1).upper()
                if _is_valid_motorway_for_country(country, candidate):
                    return candidate
    return None


class _EuCetCestFallback(tzinfo):
    """Stdlib CET/CEST fallback (EU DST: last Sunday of March 01:00 UTC to last Sunday of October 01:00 UTC)."""

    @staticmethod
    def _last_sunday_utc(year: int, month: int) -> datetime:
        last_day = 31
        d = datetime(year, month, last_day, 1, 0, tzinfo=timezone.utc)
        offset = (d.weekday() + 1) % 7
        return d - timedelta(days=offset)

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(hours=1)
        utc_dt = dt.replace(tzinfo=timezone.utc) - timedelta(hours=1)
        start = self._last_sunday_utc(utc_dt.year, 3)
        end = self._last_sunday_utc(utc_dt.year, 10)
        return timedelta(hours=2) if start <= utc_dt < end else timedelta(hours=1)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1) if self.utcoffset(dt) == timedelta(hours=2) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "CEST" if self.utcoffset(dt) == timedelta(hours=2) else "CET"


def _resolve_tz(tz_name: str) -> tzinfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return _EuCetCestFallback()


def _parse_iso_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def parse_datex_full_closures(
    xml_bytes: bytes,
    *,
    country: str,
    source_id: str,
    tz_name: str,
    road_regex: re.Pattern[str],
    doc_url: str,
    license_name: str,
    license_url: str,
    attribution: str,
    region_label: str,
    limitation: str,
    now_iso: str,
) -> tuple[list[BundleRestriction], int]:
    """Parse DATEX II v3 XML strictly accepting FULL_ROAD / CARRIAGEWAY closures; rejects roadworks & accidents."""
    root = parse_xml_safe(xml_bytes)
    tz = _resolve_tz(tz_name)
    now_dt = _parse_iso_dt(now_iso) or datetime.now(timezone.utc)

    pub_iso = ""
    for el in root.iter():
        if _local(el.tag) == "publicationTime" and el.text and el.text.strip():
            pub_iso = el.text.strip()
            break

    records: list[BundleRestriction] = []
    rejected = 0
    seen_ids: set[str] = set()

    for rec_el in root.iter():
        if _local(rec_el.tag) != "situationRecord":
            continue
        xsi_type = ""
        for k, v in rec_el.attrib.items():
            if k.endswith("type"):
                xsi_type = v.lower()
                break
        if "accident" in xsi_type or "maintenanceworks" in xsi_type:
            rejected += 1
            continue

        mgmt_type = ""
        validity_status = ""
        start_raw = ""
        end_raw = ""
        comment = ""

        for child in rec_el.iter():
            lt = _local(child.tag)
            txt = (child.text or "").strip()
            if not txt:
                continue
            if lt == "roadOrCarriagewayOrLaneManagementType":
                mgmt_type = txt.lower()
            elif lt == "validityStatus":
                validity_status = txt.lower()
            elif lt in {"overallStartTime", "startOfPeriod"} and not start_raw:
                start_raw = txt
            elif lt in {"overallEndTime", "endOfPeriod"} and not end_raw:
                end_raw = txt
            elif lt == "value" and not comment:
                comment = txt

        if validity_status in {"suspended", "cancelled"}:
            rejected += 1
            continue

        if mgmt_type == "roadclosed":
            closure_scope = "FULL_ROAD"
        elif mgmt_type == "carriagewayclosed":
            closure_scope = "CARRIAGEWAY"
        else:
            rejected += 1
            continue

        road_code = _extract_motorway_code_from_record(rec_el, country, road_regex)
        if not road_code:
            # Fail-closed: never emit records without a verified motorway code (e.g. AlertC-only or non-motorway).
            rejected += 1
            continue

        start_dt = _parse_iso_dt(start_raw)
        end_dt = _parse_iso_dt(end_raw)
        if start_dt is None or end_dt is None or end_dt <= start_dt or end_dt <= now_dt:
            rejected += 1
            continue

        s_local = start_dt.astimezone(tz)
        e_local = end_dt.astimezone(tz)
        rec_id_attr = rec_el.attrib.get("id", f"{road_code}_{s_local.date().isoformat()}")
        uid = f"{source_id}_{rec_id_attr}"
        if uid in seen_ids:
            continue
        seen_ids.add(uid)

        t_start = f"{s_local.hour:02d}:{s_local.minute:02d}"
        t_end = f"{e_local.hour:02d}:{e_local.minute:02d}"
        if t_end == "00:00" and e_local.date() > s_local.date():
            t_end = "24:00"

        records.append(
            BundleRestriction(
                id=uid,
                sourceId=source_id,
                country=country,
                region=region_label,
                roadNumber=road_code,
                kmStart="-",
                kmEnd="-",
                direction="Conform anunțului oficial",
                dateIso=s_local.date().isoformat(),
                endDateIso=e_local.date().isoformat(),
                timeStart=t_start,
                timeEnd=t_end,
                timeZoneId=tz_name,
                category="PLANNED_CLOSURE",
                closureScope=closure_scope,
                severity="FULL_BAN",
                vehicleCategory="ALL_HEAVY",
                massBasis="ALL_VEHICLES_CLOSURE",
                thresholdOperator="ALL_VEHICLES",
                thresholdKg=None,
                reason="Închidere totală drum / cale de rulare (instantaneu de luni)",
                summaryRo=f"Instantaneu de luni — închidere totală pe {road_code} ({region_label}). Nu este în timp real.",
                originalTextVerbatim=(comment or f"{mgmt_type} {road_code}")[:700],
                exemptions="",
                trailerConditions="",
                appliesToNetwork=False,
                applicableRegions=[region_label],
                isAutonomousZone=(country == "BE"),
                actIdentifier=rec_id_attr,
                baseActId=source_id,
                modificationActId="",
                legalReference=f"{region_label} DATEX II v3 ({mgmt_type})",
                licenseName=license_name,
                licenseUrl=license_url,
                attribution=attribution,
                documentUrl=doc_url,
                documentLocation=rec_id_attr,
                documentVersion=pub_iso or now_iso[:10],
                publishedAtIso=pub_iso or now_iso,
                modifiedAtIso=pub_iso or now_iso,
                lastVerifiedAtIso=now_iso,
                validFromIso=s_local.date().isoformat(),
                validUntilIso=e_local.date().isoformat(),
                recurrenceRule="",
                sourceLanguage="nl",
                coverageLimitation=limitation,
            )
        )

    return records, rejected


def collect_nl_ndw(client: SafeHttpClient, now_iso: str) -> CollectorOutput:
    try:
        res = client.get_bytes(NL_AFSLUITINGEN_URL, max_bytes=25 * 1024 * 1024)
        xml_bytes = decompress_gzip_bounded(res.body, max_uncompressed=40 * 1024 * 1024)
        records, _ = parse_datex_full_closures(
            xml_bytes,
            country="NL",
            source_id="nl_ndw_afsluitingen",
            tz_name="Europe/Amsterdam",
            road_regex=_NL_ROAD_RE,
            doc_url=NL_AFSLUITINGEN_URL,
            license_name=NL_LICENSE_NAME,
            license_url=NL_LICENSE_URL,
            attribution=NL_ATTRIBUTION,
            region_label="Olanda (NDW)",
            limitation="Instantaneu de luni doar pentru închideri totale pe autostrăzi A (NDW). Nu este în timp real; lucrările parțiale sunt excluse.",
            now_iso=now_iso,
        )
        months = sorted({r.dateIso[:7] for r in records}) or [now_iso[:7]]
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="nl_ndw_afsluitingen",
                country="NL",
                displayName="NL NDW Afsluitingen (Instantaneu luni)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=NL_DOCS_URL,
                licenseName=NL_LICENSE_NAME,
                attribution=NL_ATTRIBUTION,
                coveredPeriod=f"NL NDW ({now_iso[:10]})",
                coveredMonths=months,
                limitation="Instantaneu de luni, doar închideri totale; fără interdicții generale de weekend.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="nl_ndw_afsluitingen",
                country="NL",
                displayName="NL NDW Afsluitingen (Instantaneu luni)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=NL_DOCS_URL,
                licenseName=NL_LICENSE_NAME,
                attribution=NL_ATTRIBUTION,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )


def collect_be_flanders(client: SafeHttpClient, now_iso: str) -> CollectorOutput:
    try:
        res = client.get_bytes(BE_VLAANDEREN_URL, max_bytes=25 * 1024 * 1024)
        xml_bytes = decompress_gzip_bounded(res.body, max_uncompressed=40 * 1024 * 1024)
        records, _ = parse_datex_full_closures(
            xml_bytes,
            country="BE",
            source_id="be_vlaanderen_datex2",
            tz_name="Europe/Brussels",
            road_regex=_BE_ROAD_RE,
            doc_url=BE_VLAANDEREN_URL,
            license_name=BE_LICENSE_NAME,
            license_url=BE_LICENSE_URL,
            attribution=BE_ATTRIBUTION,
            region_label="Belgia — Flandra",
            limitation="Exclusiv Flandra (nu acoperă Valonia sau Bruxelles); instantaneu de luni al închiderilor totale, nu este în timp real.",
            now_iso=now_iso,
        )
        months = sorted({r.dateIso[:7] for r in records}) or [now_iso[:7]]
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="be_vlaanderen_datex2",
                country="BE",
                displayName="BE Flandra DATEX II v3 (Instantaneu luni)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=BE_DOCS_URL,
                licenseName=BE_LICENSE_NAME,
                attribution=BE_ATTRIBUTION,
                coveredPeriod=f"BE Flandra ({now_iso[:10]})",
                coveredMonths=months,
                limitation="Exclusiv Flandra (Valonia și Bruxelles neacoperite); fără interdicții generale de weekend.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="be_vlaanderen_datex2",
                country="BE",
                displayName="BE Flandra DATEX II v3 (Instantaneu luni)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=BE_DOCS_URL,
                licenseName=BE_LICENSE_NAME,
                attribution=BE_ATTRIBUTION,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )
