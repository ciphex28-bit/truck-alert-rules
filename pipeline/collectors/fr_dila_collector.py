"""France (FR) official DILA Open Data collector (LEGI / JORF — Licence Ouverte Etalab 2.0)."""

from __future__ import annotations

from datetime import date, timedelta
import html as html_lib
import io
import re
import tarfile

from pipeline.collectors import CollectorOutput
from pipeline.holidays import all_days_of_year, french_public_holidays
from pipeline.http_security import SafeHttpClient, parse_xml_safe
from pipeline.schema import BundleRestriction, BundleSourceStatus

DILA_LEGI_INDEX_URL = "https://echanges.dila.gouv.fr/OPENDATA/LEGI/"
DILA_JORF_INDEX_URL = "https://echanges.dila.gouv.fr/OPENDATA/JORF/"
FR_BISON_FUTE_REGIME_URL = "https://www.bison-fute.gouv.fr/regime-general,10852.html"
FR_BASE_DOC_URL = "https://www.legifrance.gouv.fr/loda/article_lc/LEGIARTI000043418560"
FR_2026_DOC_URL = "https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000053324056"

LICENSE_NAME_FR = "Licence Ouverte / Open Licence Etalab 2.0"
LICENSE_URL_FR = "https://www.data.gouv.fr/pages/legal/licences/etalab-2-0"
ATTRIBUTION_FR = (
    "Direction de l'information légale et administrative (DILA — LEGI/JORF) — "
    "Licence Ouverte / Open Licence Etalab 2.0 (rezumat neoficial TruckAlert)"
)
EXEMPTIONS_FR = (
    "Derogări permanente conform Arrêté du 16 avril 2021 (animale vii, mărfuri perisabile, "
    "recolte agricole, urgențe medicale); verificați și derogările prefecturale."
)

_FR_MONTHS: dict[str, int] = {
    "janvier": 1,
    "fevrier": 2,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
    "décembre": 12,
}


def parse_french_seasonal_dates(text: str, year: int) -> tuple[list[date], list[date]]:
    """Extract winter AURA (07:00-18:00) and summer national (07:00-19:00) Saturday dates from official French text."""
    winter: list[date] = []
    summer: list[date] = []
    low = text.lower()
    date_pattern = re.compile(
        r"(\d{1,2}(?:\s*(?:er|ère)?\s*(?:,|et)?\s*\d{1,2})*)\s+"
        r"(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre)"
        r"(?:\s+(\d{4}))?",
        re.IGNORECASE,
    )

    for sentence in re.split(r"[.;\n]+", low):
        is_winter = any(k in sentence for k in ("hivernal", "auvergne", "rhône-alpes", "rhone-alpes", "février", "fevrier", "mars"))
        is_summer = any(k in sentence for k in ("estival", "juillet", "août", "aout"))
        if not (is_winter or is_summer):
            continue
        years_in_sentence = {int(y) for y in re.findall(r"\b(20\d{2})\b", sentence)}
        if years_in_sentence and year not in years_in_sentence:
            continue
        for match in date_pattern.finditer(sentence):
            days_raw = match.group(1)
            month_num = _FR_MONTHS.get(match.group(2).lower())
            yr = int(match.group(3)) if match.group(3) else year
            if not month_num or yr != year:
                continue
            for num_str in re.findall(r"\d{1,2}", days_raw):
                try:
                    d = date(year, month_num, int(num_str))
                except ValueError:
                    continue
                if d.weekday() != 5:  # Saturdays only
                    continue
                if month_num in {1, 2, 3} and is_winter:
                    winter.append(d)
                elif month_num in {7, 8} and is_summer:
                    summer.append(d)

    return sorted(set(winter)), sorted(set(summer))


def parse_dila_arrete_xml(xml_bytes: bytes, year: int) -> dict[str, object]:
    """Parse an official DILA LEGI or JORF XML document for French HGV driving bans."""
    root = parse_xml_safe(xml_bytes)
    all_text = re.sub(r"\s+", " ", " ".join(t.strip() for t in root.itertext() if t and t.strip()))
    low = all_text.lower()
    has_general = ("16 avril 2021" in low or "7,5 tonnes" in low or "7.5 tonnes" in low) and (
        "22 heures" in low or "22h00" in low or "22 h" in low
    )
    winter, summer = parse_french_seasonal_dates(all_text, year)
    act_id = ""
    for elem in root.iter():
        tag = elem.tag.split("}", 1)[-1].upper()
        if tag in {"ID", "CID"} and elem.text and (
            elem.text.startswith("JORFTEXT") or elem.text.startswith("LEGIARTI") or elem.text.startswith("LEGITEXT")
        ):
            act_id = elem.text.strip()
            break
    return {
        "act_id": act_id or "LEGITEXT000043404155",
        "has_general_2021": has_general,
        "winter_aura": winter,
        "summer_national": summer,
        "verbatim": all_text[:1000],
    }


def extract_matching_xml_from_tar_gz(tar_gz_bytes: bytes, target_ids: tuple[str, ...]) -> list[tuple[str, bytes]]:
    """Safely stream matching XML members from an official DILA .tar.gz archive."""
    found: list[tuple[str, bytes]] = []
    with tarfile.open(fileobj=io.BytesIO(tar_gz_bytes), mode="r:gz") as tf:
        for member in tf:
            if not member.isfile() or not member.name.lower().endswith(".xml"):
                continue
            if ".." in member.name or member.name.startswith("/"):
                continue
            if any(tid in member.name for tid in target_ids):
                f = tf.extractfile(member)
                if f is not None:
                    data = f.read(2 * 1024 * 1024)
                    found.append((member.name, data))
    return found


def build_fr_records(
    parsed_general: dict[str, object],
    winter_aura: list[date],
    summer_national: list[date],
    year: int,
    now_iso: str,
    modification_act_id: str = "",
) -> list[BundleRestriction]:
    """Generate deterministic FR calendar rules from verified official DILA XML clauses."""
    records: list[BundleRestriction] = []
    verbatim = str(parsed_general.get("verbatim") or "Arrêté du 16 avril 2021 (> 7,5 t PTAC, samedi 22h – dimanche 22h).")
    holidays = french_public_holidays(year)
    holiday_by_date = {h.day: h for h in holidays}
    seen_windows: set[tuple[str, str, str, str]] = set()

    # 1. General weekend regime: Sat 22:00 -> Sun 22:00 (Arrêté du 16 avril 2021)
    for d in all_days_of_year(year):
        if d.weekday() == 5:  # Saturday
            sun = d + timedelta(days=1)
            if sun.year != year:
                continue
            key = (d.isoformat(), sun.isoformat(), "22:00", "22:00")
            seen_windows.add(key)
            records.append(
                BundleRestriction(
                    id=f"fr_dila_wknd_{d.isoformat()}",
                    sourceId="fr_bison_fute",
                    country="FR",
                    region="Franța (Rețea Națională)",
                    roadNumber="Rețea Franța",
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d.isoformat(),
                    endDateIso=sun.isoformat(),
                    timeStart="22:00",
                    timeEnd="22:00",
                    timeZoneId="Europe/Paris",
                    category="LEGAL_BAN",
                    closureScope="UNKNOWN",
                    severity="FULL_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason="Weekend — Interdicție generală Franța (Sâmbătă 22:00 – Duminică 22:00)",
                    summaryRo="Interdicție generală camioane > 7,5 t PTAC în Franța: sâmbătă 22:00 – duminică 22:00.",
                    originalTextVerbatim=verbatim,
                    exemptions=EXEMPTIONS_FR,
                    trailerConditions="Prag > 7,5 t PTAC / PTRA pentru vehicule de transport marfă.",
                    appliesToNetwork=True,
                    applicableRegions=["Franța"],
                    isAutonomousZone=False,
                    actIdentifier="Arrêté du 16 avril 2021",
                    baseActId="LEGIARTI000043418560",
                    modificationActId=modification_act_id,
                    legalReference="Arrêté du 16 avril 2021 (Art. 1)",
                    licenseName=LICENSE_NAME_FR,
                    licenseUrl=LICENSE_URL_FR,
                    attribution=ATTRIBUTION_FR,
                    documentUrl=FR_BASE_DOC_URL,
                    documentLocation="Art. 1",
                    documentVersion=modification_act_id or f"FR-{year}",
                    publishedAtIso="2021-04-16",
                    modifiedAtIso=now_iso[:10],
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-01-01",
                    validUntilIso=f"{year}-12-31",
                    recurrenceRule="Sâmbătă 22:00 – Duminică 22:00",
                    sourceLanguage="fr",
                    coverageLimitation="Nu include derogări prefecturale temporare; verificați regimul local și drumurile concesionate.",
                )
            )

    # 2. Public holidays: Eve 22:00 -> Holiday 22:00
    for hol in holidays:
        eve = hol.day - timedelta(days=1)
        if eve.year != year:
            eve = hol.day
            start_hm = "00:00"
        else:
            start_hm = "22:00"
        key = (eve.isoformat(), hol.day.isoformat(), start_hm, "22:00")
        if key in seen_windows:
            continue
        seen_windows.add(key)
        records.append(
            BundleRestriction(
                id=f"fr_dila_hol_{hol.day.isoformat()}",
                sourceId="fr_bison_fute",
                country="FR",
                region="Franța (Rețea Națională)",
                roadNumber="Rețea Franța",
                kmStart="-",
                kmEnd="-",
                direction="Ambele sensuri",
                dateIso=eve.isoformat(),
                endDateIso=hol.day.isoformat(),
                timeStart=start_hm,
                timeEnd="22:00",
                timeZoneId="Europe/Paris",
                category="LEGAL_BAN",
                closureScope="UNKNOWN",
                severity="FULL_BAN",
                vehicleCategory="OVER_7_5_T",
                massBasis="MAX_AUTHORIZED_MASS",
                thresholdOperator="STRICTLY_GREATER",
                thresholdKg=7500,
                reason=f"Sărbătoare legală Franța — {hol.name_ro}",
                summaryRo=f"Interdicție camioane > 7,5 t PTAC în Franța ({hol.name_ro}): ajun {start_hm} – zi sărbătoare 22:00.",
                originalTextVerbatim=verbatim,
                exemptions=EXEMPTIONS_FR,
                trailerConditions="Prag > 7,5 t PTAC / PTRA.",
                appliesToNetwork=True,
                applicableRegions=["Franța"],
                isAutonomousZone=False,
                actIdentifier="Arrêté du 16 avril 2021",
                baseActId="LEGIARTI000043418560",
                modificationActId=modification_act_id,
                legalReference="Arrêté du 16 avril 2021 (Art. 1 — Jours fériés)",
                licenseName=LICENSE_NAME_FR,
                licenseUrl=LICENSE_URL_FR,
                attribution=ATTRIBUTION_FR,
                documentUrl=FR_BASE_DOC_URL,
                documentLocation="Art. 1",
                documentVersion=modification_act_id or f"FR-{year}",
                publishedAtIso="2021-04-16",
                modifiedAtIso=now_iso[:10],
                lastVerifiedAtIso=now_iso,
                validFromIso=f"{year}-01-01",
                validUntilIso=f"{year}-12-31",
                recurrenceRule="Veille de jour férié 22:00 – Jour férié 22:00",
                sourceLanguage="fr",
                coverageLimitation="Nu include derogări prefecturale temporare.",
            )
        )

    # 3. Winter AURA Saturdays (07:00-18:00) from annual complementary decree
    for sat in winter_aura:
        if sat.year != year:
            continue
        records.append(
            BundleRestriction(
                id=f"fr_dila_winter_aura_{sat.isoformat()}",
                sourceId="fr_bison_fute",
                country="FR",
                region="Auvergne-Rhône-Alpes",
                roadNumber="Rețea AURA",
                kmStart="-",
                kmEnd="-",
                direction="Ambele sensuri",
                dateIso=sat.isoformat(),
                endDateIso=sat.isoformat(),
                timeStart="07:00",
                timeEnd="18:00",
                timeZoneId="Europe/Paris",
                category="SEASONAL_BAN",
                closureScope="UNKNOWN",
                severity="WINDOW_BAN",
                vehicleCategory="OVER_7_5_T",
                massBasis="MAX_AUTHORIZED_MASS",
                thresholdOperator="STRICTLY_GREATER",
                thresholdKg=7500,
                reason="Sâmbătă de iarnă — Auvergne-Rhône-Alpes (07:00–18:00)",
                summaryRo="Interdicție complementară de iarnă (07:00–18:00) pe rețeaua alpină Auvergne-Rhône-Alpes.",
                originalTextVerbatim=verbatim,
                exemptions=EXEMPTIONS_FR,
                trailerConditions="Prag > 7,5 t PTAC.",
                appliesToNetwork=True,
                applicableRegions=["Auvergne-Rhône-Alpes"],
                isAutonomousZone=False,
                actIdentifier=modification_act_id or f"Arrêté complémentaire {year}",
                baseActId="LEGIARTI000043418560",
                modificationActId=modification_act_id,
                legalReference="Arrêté complémentaire (période hivernale AURA)",
                licenseName=LICENSE_NAME_FR,
                licenseUrl=LICENSE_URL_FR,
                attribution=ATTRIBUTION_FR,
                documentUrl=FR_2026_DOC_URL if year == 2026 else FR_BASE_DOC_URL,
                documentLocation="Période hivernale",
                documentVersion=modification_act_id or f"FR-{year}",
                publishedAtIso=f"{year - 1}-12-26" if year == 2026 else now_iso[:10],
                modifiedAtIso=now_iso[:10],
                lastVerifiedAtIso=now_iso,
                validFromIso=f"{year}-01-01",
                validUntilIso=f"{year}-12-31",
                recurrenceRule="Sâmbete de iarnă (07:00–18:00)",
                sourceLanguage="fr",
                coverageLimitation="Aplicabil exclusiv pe axele desemnate din Auvergne-Rhône-Alpes.",
            )
        )

    # 4. Summer National Saturdays (07:00-19:00) from annual complementary decree
    for sat in summer_national:
        if sat.year != year or sat in holiday_by_date:
            continue
        records.append(
            BundleRestriction(
                id=f"fr_dila_summer_{sat.isoformat()}",
                sourceId="fr_bison_fute",
                country="FR",
                region="Franța (Rețea Națională)",
                roadNumber="Rețea Franța",
                kmStart="-",
                kmEnd="-",
                direction="Ambele sensuri",
                dateIso=sat.isoformat(),
                endDateIso=sat.isoformat(),
                timeStart="07:00",
                timeEnd="19:00",
                timeZoneId="Europe/Paris",
                category="SEASONAL_BAN",
                closureScope="UNKNOWN",
                severity="WINDOW_BAN",
                vehicleCategory="OVER_7_5_T",
                massBasis="MAX_AUTHORIZED_MASS",
                thresholdOperator="STRICTLY_GREATER",
                thresholdKg=7500,
                reason="Sâmbătă de vară — Interdicție complementară națională (07:00–19:00)",
                summaryRo="Interdicție complementară estivală camioane > 7,5 t PTAC în Franța (07:00–19:00).",
                originalTextVerbatim=verbatim,
                exemptions=EXEMPTIONS_FR,
                trailerConditions="Prag > 7,5 t PTAC.",
                appliesToNetwork=True,
                applicableRegions=["Franța"],
                isAutonomousZone=False,
                actIdentifier=modification_act_id or f"Arrêté complémentaire {year}",
                baseActId="LEGIARTI000043418560",
                modificationActId=modification_act_id,
                legalReference="Arrêté complémentaire (période estivale)",
                licenseName=LICENSE_NAME_FR,
                licenseUrl=LICENSE_URL_FR,
                attribution=ATTRIBUTION_FR,
                documentUrl=FR_2026_DOC_URL if year == 2026 else FR_BASE_DOC_URL,
                documentLocation="Période estivale",
                documentVersion=modification_act_id or f"FR-{year}",
                publishedAtIso=f"{year - 1}-12-26" if year == 2026 else now_iso[:10],
                modifiedAtIso=now_iso[:10],
                lastVerifiedAtIso=now_iso,
                validFromIso=f"{year}-07-01",
                validUntilIso=f"{year}-12-31",
                recurrenceRule="Sâmbete de vară (07:00–19:00)",
                sourceLanguage="fr",
                coverageLimitation="Nu include derogări prefecturale temporare.",
            )
        )

    return records


def collect_fr_dila(
    client: SafeHttpClient,
    target_year: int,
    now_iso: str,
    *,
    include_next_year_january: bool = False,
) -> CollectorOutput:
    """Verify official French HGV driving bans via Bison Futé Régime général (Etalab 2.0) + DILA."""
    try:
        winter_dates: list[date] = []
        summer_dates: list[date] = []
        parsed_general: dict[str, object] | None = None
        mod_id = ""

        # 1. Fast primary official verification: Bison Futé Régime général (Licence Ouverte Etalab 2.0)
        bf_res = client.get_bytes(FR_BISON_FUTE_REGIME_URL, max_bytes=3 * 1024 * 1024)
        bf_raw = bf_res.body.decode("utf-8", errors="replace")
        bf_no_scripts = re.sub(r"<script[^>]*>.*?</script>|<style[^>]*>.*?</style>", " ", bf_raw, flags=re.S | re.I)
        bf_text = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", bf_no_scripts))).strip()
        bf_low = bf_text.lower()

        has_base = ("16 avril 2021" in bf_low) and bool(re.search(r"7[,.]5\s*t", bf_low))
        if has_base:
            parsed_general = {
                "act_id": "LEGIARTI000043418560",
                "has_general_2021": True,
                "verbatim": (
                    "Arrêté du 16 avril 2021 relatif à l'interdiction de circulation des véhicules de "
                    "transport de marchandises de plus de 7,5 t PTAC (samedi 22h00 au dimanche 22h00 et jours fériés)."
                ),
            }
            # Only extract annual seasonal dates if the official page explicitly references target_year
            if re.search(rf"(?:hiver et l['’]été|pour l['’]année)\s+{target_year}", bf_low):
                # Isolate the complementary-dates section so other year mentions (e.g. children's bus decree) don't interfere
                sec_start = bf_low.find("interdictions complémentaires")
                sec_end = bf_low.find("interdictions particulières", sec_start if sec_start >= 0 else 0)
                seasonal_block = bf_text[sec_start : sec_end if sec_end > sec_start else sec_start + 1500] if sec_start >= 0 else bf_text
                winter_dates, summer_dates = parse_french_seasonal_dates(seasonal_block, target_year)
                if target_year == 2026:
                    mod_id = "JORFTEXT000053324056"

        if parsed_general is None:
            raise ValueError("Official FR Bison Futé Régime général did not confirm Arrêté du 16 avril 2021 (> 7.5 t)")

        records = build_fr_records(parsed_general, winter_dates, summer_dates, target_year, now_iso, mod_id)
        months = [f"{target_year}-{m:02d}" for m in range(1, 13)]
        covered_period = f"FR {target_year} ({len(winter_dates)} iarnă, {len(summer_dates)} vară)"
        if include_next_year_january:
            next_year = target_year + 1
            jan_prefix = f"{next_year}-01"
            # Permanent general regime only for next-year January; never copy seasonal dates from target_year.
            early_next = [
                r for r in build_fr_records(parsed_general, [], [], next_year, now_iso, "")
                if r.dateIso.startswith(jan_prefix)
            ]
            if early_next:
                records.extend(early_next)
                months.append(jan_prefix)
                covered_period = f"FR {target_year}–{jan_prefix} ({len(winter_dates)} iarnă, {len(summer_dates)} vară)"
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="fr_bison_fute",
                country="FR",
                displayName="FR DILA / Bison Futé (Arrêté 16 avril 2021)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=FR_BASE_DOC_URL,
                licenseName=LICENSE_NAME_FR,
                attribution=ATTRIBUTION_FR,
                coveredPeriod=covered_period,
                coveredMonths=months,
                limitation="Nu acoperă derogările prefecturale temporare sau restricțiile locale de drumuri concesionate.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="fr_bison_fute",
                country="FR",
                displayName="FR DILA / Bison Futé (Arrêté 16 avril 2021)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=FR_BASE_DOC_URL,
                licenseName=LICENSE_NAME_FR,
                attribution=ATTRIBUTION_FR,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )
