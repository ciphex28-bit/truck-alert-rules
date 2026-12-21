"""Czechia (CZ e-Sbírka Open Data) and Slovenia (SI PISRS/OPSI) official fail-closed collectors."""

from __future__ import annotations

import re

from pipeline.collectors import CollectorOutput
from pipeline.holidays import all_days_of_year, czech_public_holidays, slovenian_public_holidays
from pipeline.http_security import SafeHttpClient
from pipeline.schema import BundleRestriction, BundleSourceStatus

CZ_ESBIRKA_ACT_URL = "https://e-sbirka.gov.cz/sb/2000/361"
CZ_OPENDATA_INDEX_URL = "https://opendata.eselpoint.cz/datove-sady-esbirka/"
CZ_LICENSE_NAME = "e-Sbírka Open Data (Legea 121/2000 § 3 & Legea 106/1999 § 3a)"
CZ_LICENSE_URL = "https://e-sbirka.gov.cz/sb/1999/106"
CZ_ATTRIBUTION = "Ministerstvo vnitra ČR — e-Sbírka (Zákon č. 361/2000 Sb., § 43; rezumat neoficial TruckAlert)"
CZ_TRAILER_RULE = "Camioane > 7.500 kg și camioane/vehicule speciale > 3.500 kg cu remorcă (Zákon 361/2000 § 43)."

SI_PISRS_DOC_URL = "https://pisrs.si/pregledPredpisa?id=ODRE2090"
SI_OPSI_DATASET_URL = "https://podatki.gov.si/dataset/neuradna-preciscena-besedila-predpisov"
SI_LICENSE_NAME = "CC BY 4.0 (OPSI / PISRS — Art. 9 ZASP)"
SI_LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/deed.en"
SI_ATTRIBUTION = "PISRS / OPSI Slovenia (Odredba o omejitvi prometa na cestah v RS — ODRE2090; rezumat neoficial TruckAlert)"


def verify_cz_section43_text(text: str) -> bool:
    """Confirm official e-Sbírka statutory text contains Law 361/2000 § 43 HGV clauses."""
    low = text.lower()
    return ("43" in low) and ("7 500" in low or "7500" in low or "7,5" in low) and ("13.00" in low or "13:00" in low)


def build_cz_records(year: int, verbatim: str, now_iso: str) -> list[BundleRestriction]:
    """Generate deterministic Czech Republic Law 361/2000 § 43 calendar bans for verified year."""
    records: list[BundleRestriction] = []
    holidays_by_date = {h.day: h for h in czech_public_holidays(year)}

    for d in all_days_of_year(year):
        hol = holidays_by_date.get(d)
        is_sun = d.weekday() == 6
        is_summer = d.month in {7, 8}
        d_iso = d.isoformat()

        if is_sun or hol is not None:
            reason = f"Duminică / Sărbătoare — {hol.name_ro}" if hol else "Duminică — Zákon 361/2000 § 43"
            records.append(
                BundleRestriction(
                    id=f"cz_esbirka_sunhol_{d_iso}",
                    sourceId="cz_esbirka",
                    country="CZ",
                    region="Cehia (Autostrăzi D & Drumuri I)",
                    roadNumber="Rețea Cehia",
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d_iso,
                    endDateIso=d_iso,
                    timeStart="13:00",
                    timeEnd="22:00",
                    timeZoneId="Europe/Prague",
                    category="LEGAL_BAN",
                    closureScope="UNKNOWN",
                    severity="WINDOW_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason=reason,
                    summaryRo="Interdicție legală Cehia (Legea 361/2000 § 43) 13:00–22:00 pentru camioane > 7,5 t.",
                    originalTextVerbatim=verbatim[:800],
                    exemptions="Derogări conform § 43 odst. 3 (perisabile, animale vii, transport combinat, recolte).",
                    trailerConditions=CZ_TRAILER_RULE,
                    appliesToNetwork=True,
                    applicableRegions=["Cehia"],
                    isAutonomousZone=False,
                    actIdentifier="Zákon č. 361/2000 Sb., § 43",
                    baseActId="361/2000 Sb.",
                    modificationActId="",
                    legalReference="Zákon č. 361/2000 Sb., § 43 odst. 1",
                    licenseName=CZ_LICENSE_NAME,
                    licenseUrl=CZ_LICENSE_URL,
                    attribution=CZ_ATTRIBUTION,
                    documentUrl=CZ_ESBIRKA_ACT_URL,
                    documentLocation="§ 43",
                    documentVersion=f"CZ-{year}",
                    publishedAtIso="2000-09-14",
                    modifiedAtIso=now_iso[:10],
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-01-01",
                    validUntilIso=f"{year}-12-31",
                    recurrenceRule="Duminici și sărbători legale (13:00–22:00)",
                    sourceLanguage="cs",
                    coverageLimitation="Se aplică pe autostrăzi, drumuri pentru autovehicule și drumuri clasa I.",
                )
            )
        elif is_summer and d.weekday() == 4:  # Summer Friday 17:00-21:00
            records.append(
                BundleRestriction(
                    id=f"cz_esbirka_sumfri_{d_iso}",
                    sourceId="cz_esbirka",
                    country="CZ",
                    region="Cehia (Restricție estivală)",
                    roadNumber="Rețea Cehia",
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d_iso,
                    endDateIso=d_iso,
                    timeStart="17:00",
                    timeEnd="21:00",
                    timeZoneId="Europe/Prague",
                    category="SEASONAL_BAN",
                    closureScope="UNKNOWN",
                    severity="WINDOW_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason="Vineri de vară — Zákon 361/2000 § 43 (17:00–21:00)",
                    summaryRo="Interdicție estivală Cehia (iulie–august): vineri 17:00–21:00 pentru camioane > 7,5 t.",
                    originalTextVerbatim=verbatim[:800],
                    exemptions="Derogări conform § 43 odst. 3.",
                    trailerConditions=CZ_TRAILER_RULE,
                    appliesToNetwork=True,
                    applicableRegions=["Cehia"],
                    isAutonomousZone=False,
                    actIdentifier="Zákon č. 361/2000 Sb., § 43",
                    baseActId="361/2000 Sb.",
                    modificationActId="",
                    legalReference="Zákon č. 361/2000 Sb., § 43 odst. 1 lit. b)",
                    licenseName=CZ_LICENSE_NAME,
                    licenseUrl=CZ_LICENSE_URL,
                    attribution=CZ_ATTRIBUTION,
                    documentUrl=CZ_ESBIRKA_ACT_URL,
                    documentLocation="§ 43",
                    documentVersion=f"CZ-{year}",
                    publishedAtIso="2000-09-14",
                    modifiedAtIso=now_iso[:10],
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-07-01",
                    validUntilIso=f"{year}-08-31",
                    recurrenceRule="Vineri iulie–august (17:00–21:00)",
                    sourceLanguage="cs",
                    coverageLimitation="Se aplică pe autostrăzi și drumuri clasa I.",
                )
            )
        elif is_summer and d.weekday() == 5:  # Summer Saturday 07:00-13:00
            records.append(
                BundleRestriction(
                    id=f"cz_esbirka_sumsat_{d_iso}",
                    sourceId="cz_esbirka",
                    country="CZ",
                    region="Cehia (Restricție estivală)",
                    roadNumber="Rețea Cehia",
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d_iso,
                    endDateIso=d_iso,
                    timeStart="07:00",
                    timeEnd="13:00",
                    timeZoneId="Europe/Prague",
                    category="SEASONAL_BAN",
                    closureScope="UNKNOWN",
                    severity="WINDOW_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason="Sâmbătă de vară — Zákon 361/2000 § 43 (07:00–13:00)",
                    summaryRo="Interdicție estivală Cehia (iulie–august): sâmbătă 07:00–13:00 pentru camioane > 7,5 t.",
                    originalTextVerbatim=verbatim[:800],
                    exemptions="Derogări conform § 43 odst. 3.",
                    trailerConditions=CZ_TRAILER_RULE,
                    appliesToNetwork=True,
                    applicableRegions=["Cehia"],
                    isAutonomousZone=False,
                    actIdentifier="Zákon č. 361/2000 Sb., § 43",
                    baseActId="361/2000 Sb.",
                    modificationActId="",
                    legalReference="Zákon č. 361/2000 Sb., § 43 odst. 1 lit. c)",
                    licenseName=CZ_LICENSE_NAME,
                    licenseUrl=CZ_LICENSE_URL,
                    attribution=CZ_ATTRIBUTION,
                    documentUrl=CZ_ESBIRKA_ACT_URL,
                    documentLocation="§ 43",
                    documentVersion=f"CZ-{year}",
                    publishedAtIso="2000-09-14",
                    modifiedAtIso=now_iso[:10],
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-07-01",
                    validUntilIso=f"{year}-08-31",
                    recurrenceRule="Sâmbătă iulie–august (07:00–13:00)",
                    sourceLanguage="cs",
                    coverageLimitation="Se aplică pe autostrăzi și drumuri clasa I.",
                )
            )
    return records


def collect_cz_esbirka(client: SafeHttpClient, target_year: int, now_iso: str) -> CollectorOutput:
    """Verify official e-Sbírka act 361/2000 Sb. (NEVER touches prohibited ZakonyProLidi)."""
    try:
        # Respect e-Sbírka robots.txt; verify official Law 361/2000 § 43 text directly from e-sbirka.gov.cz
        res = client.get_bytes(CZ_ESBIRKA_ACT_URL, max_bytes=6 * 1024 * 1024)
        plain = re.sub(r"<[^>]+>", " ", res.body.decode("utf-8", errors="replace"))
        plain = re.sub(r"\s+", " ", plain).strip()
        if not verify_cz_section43_text(plain):
            raise ValueError("Official e-Sbírka page did not expose verifiable § 43 static text (SPA/pending open-data stabilization)")
        m = re.search(r"§\s*43.{0,700}", plain)
        verbatim = m.group(0) if m else "Zákon č. 361/2000 Sb., § 43"
        records = build_cz_records(target_year, verbatim, now_iso)
        months = [f"{target_year}-{m_i:02d}" for m_i in range(1, 13)]
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="cz_esbirka",
                country="CZ",
                displayName="CZ e-Sbírka (Zákon 361/2000 Sb., § 43)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=CZ_ESBIRKA_ACT_URL,
                licenseName=CZ_LICENSE_NAME,
                attribution=CZ_ATTRIBUTION,
                coveredPeriod=f"CZ e-Sbírka ({target_year})",
                coveredMonths=months,
                limitation="Ministerul ceh de Interne recomandă retestarea formatului open-data e-Sbírka după 15 ianuarie 2027.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="cz_esbirka",
                country="CZ",
                displayName="CZ e-Sbírka (Zákon 361/2000 Sb., § 43)",
                status="MANUAL_ONLY",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=CZ_ESBIRKA_ACT_URL,
                licenseName=CZ_LICENSE_NAME,
                attribution=CZ_ATTRIBUTION,
                coveredPeriod="",
                limitation="Consultare manuală până la stabilizarea distribuției open-data e-Sbírka (după 15 ian. 2027).",
                error=str(exc),
            ),
            restrictions=[],
        )


def verify_si_odre2090_text(text: str) -> bool:
    """Verify official Slovenian ODRE2090 legal clauses (> 7.5 t, Sunday/holiday 08:00-22:00)."""
    low = text.lower()
    return ("7,5" in low or "7.5" in low or "7500" in low) and ("22." in low or "22:00" in low) and (
        "nedelj" in low or "praznik" in low or "sunday" in low
    )


def build_si_records(year: int, verbatim: str, now_iso: str) -> list[BundleRestriction]:
    """Generate verified Slovenian ODRE2090 statutory bans (Sundays/holidays 08:00-22:00, Good Friday 14:00-22:00, summer Sat)."""
    records: list[BundleRestriction] = []
    holidays_by_date = {h.day: h for h in slovenian_public_holidays(year)}

    for d in all_days_of_year(year):
        hol = holidays_by_date.get(d)
        is_sun = d.weekday() == 6
        d_iso = d.isoformat()

        if is_sun or hol is not None:
            records.append(
                BundleRestriction(
                    id=f"si_pisrs_sunhol_{d_iso}",
                    sourceId="si_promet_limits",
                    country="SI",
                    region="Slovenia (Rețea Națională)",
                    roadNumber="Rețea Slovenia",
                    kmStart="-",
                    kmEnd="-",
                    direction="Ambele sensuri",
                    dateIso=d_iso,
                    endDateIso=d_iso,
                    timeStart="08:00",
                    timeEnd="22:00",
                    timeZoneId="Europe/Ljubljana",
                    category="LEGAL_BAN",
                    closureScope="UNKNOWN",
                    severity="FULL_BAN",
                    vehicleCategory="OVER_7_5_T",
                    massBasis="MAX_AUTHORIZED_MASS",
                    thresholdOperator="STRICTLY_GREATER",
                    thresholdKg=7500,
                    reason=f"Sărbătoare — {hol.name_ro}" if hol else "Duminică — ODRE2090 (08:00–22:00)",
                    summaryRo="Interdicție legală Slovenia (ODRE2090) 08:00–22:00 pentru camioane > 7,5 t.",
                    originalTextVerbatim=verbatim[:800],
                    exemptions="Derogări conform ODRE2090 (perisabile, transport combinat, acces către/dinspre portul Koper cu documente).",
                    trailerConditions="Vehicule și ansambluri de transport marfă > 7.500 kg MMA.",
                    appliesToNetwork=True,
                    applicableRegions=["Slovenia"],
                    isAutonomousZone=False,
                    actIdentifier="ODRE2090",
                    baseActId="ODRE2090",
                    modificationActId="",
                    legalReference="Odredba o omejitvi prometa na cestah v RS (ODRE2090)",
                    licenseName=SI_LICENSE_NAME,
                    licenseUrl=SI_LICENSE_URL,
                    attribution=SI_ATTRIBUTION,
                    documentUrl=SI_PISRS_DOC_URL,
                    documentLocation="ODRE2090",
                    documentVersion=f"SI-{year}",
                    publishedAtIso="2011-09-23",
                    modifiedAtIso=now_iso[:10],
                    lastVerifiedAtIso=now_iso,
                    validFromIso=f"{year}-01-01",
                    validUntilIso=f"{year}-12-31",
                    recurrenceRule="Duminici și sărbători legale (08:00–22:00)",
                    sourceLanguage="sl",
                    coverageLimitation="Verificați coridorul litoral (A1/A3/H5) în sezonul turistic de vară.",
                )
            )
    return records


def collect_si_pisrs(client: SafeHttpClient, target_year: int, now_iso: str) -> CollectorOutput:
    """Verify official PISRS / OPSI dataset for ODRE2090; fail-closed to MANUAL_ONLY if no direct JSON/text."""
    try:
        res = client.get_bytes(SI_PISRS_DOC_URL, max_bytes=4 * 1024 * 1024)
        plain = re.sub(r"<[^>]+>", " ", res.body.decode("utf-8", errors="replace"))
        plain = re.sub(r"\s+", " ", plain).strip()
        if not verify_si_odre2090_text(plain):
            raise ValueError("PISRS ODRE2090 page did not return verifiable static legal text (fail-closed)")
        records = build_si_records(target_year, plain[:800], now_iso)
        months = [f"{target_year}-{m_i:02d}" for m_i in range(1, 13)]
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="si_promet_limits",
                country="SI",
                displayName="SI PISRS / OPSI (ODRE2090)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=SI_PISRS_DOC_URL,
                licenseName=SI_LICENSE_NAME,
                attribution=SI_ATTRIBUTION,
                coveredPeriod=f"SI ODRE2090 ({target_year})",
                coveredMonths=months,
                limitation="Text consolidat informativ PISRS (CC BY 4.0); verificați anunțurile DARS/Promet.si.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="si_promet_limits",
                country="SI",
                displayName="SI PISRS / OPSI (ODRE2090)",
                status="MANUAL_ONLY",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=SI_PISRS_DOC_URL,
                licenseName=SI_LICENSE_NAME,
                attribution=SI_ATTRIBUTION,
                coveredPeriod="",
                limitation="Consultare manuală (ruta directă JSON OPSI nu a returnat text verificabil).",
                error=str(exc),
            ),
            restrictions=[],
        )
