"""Spain (ES) official BOE Open Data collector covering DGT National + Autonomous Zones (PV, NA, CAT)."""

from __future__ import annotations

from datetime import date
import html as html_lib
import re

from pipeline.collectors import CollectorOutput
from pipeline.http_security import SafeHttpClient
from pipeline.schema import BundleRestriction, BundleSourceStatus

# BOE Open Data REST API (respects robots.txt; avoids disallowed /diario_boe/xml.php?)
BOE_API_BASE = "https://www.boe.es/datosabiertos/api/legislacion-consolidada/id/"
BOE_DOC_BASE = "https://www.boe.es/buscar/doc.php?id="

# Mandatory BOE Condition 4 verbatim credit:
BOE_ATTRIBUTION = (
    "Basado en datos de la Agencia Estatal Boletín Oficial del Estado (https://www.boe.es) — "
    "rezumat neoficial și consolidare informativă TruckAlert, fără aprobare oficială."
)
BOE_LICENSE_NAME = "Condiciones de reutilización BOE (Ley 37/2007 & RDL 1/1996 art. 13)"
BOE_LICENSE_URL = "https://www.boe.es/informacion/aviso_legal/index.php"

TERRITORY_ACTS_2026: tuple[tuple[str, str, str, bool], ...] = (
    ("BOE-A-2026-1255", "Spania — DGT Național", "dgt_national", False),
    ("BOE-A-2026-2625", "Țara Bascilor (Trafikoa)", "pais_vasco", True),
    ("BOE-A-2026-2147", "Navarra", "navarra", True),
    ("BOE-A-2026-6095", "Catalonia (SCT)", "catalonia", True),
)

_ES_MONTHS: dict[str, int] = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

_ROAD_ES_RE = re.compile(r"\b(AP-\d{1,2}|A-\d{1,3}|N-\d{2,3})\b")
_TIME_RANGE_RE = re.compile(r"(\d{1,2})[.:,](\d{2})\s*(?:a|-|–|hasta)\s*(\d{1,2})[.:,](\d{2})")
_DATE_ES_RE = re.compile(
    r"(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)(?:\s+de\s+(\d{4}))?",
    re.IGNORECASE,
)


def _norm_hm(h: str, m: str) -> str:
    hi = int(h)
    mi = int(m)
    if hi == 24 and mi == 0:
        return "24:00"
    return f"{max(0, min(23, hi)):02d}:{max(0, min(59, mi)):02d}"


def parse_boe_document_text(
    text: str,
    act_id: str,
    territory_label: str,
    is_autonomous: bool,
    target_year: int,
    now_iso: str,
    published_iso: str = "",
    modified_iso: str = "",
    is_derogated: bool = False,
) -> list[BundleRestriction]:
    """Extract deterministic dated highway truck restrictions (> 7,500 kg / ADR) from official BOE text."""
    if is_derogated:
        return []
    records: list[BundleRestriction] = []
    doc_url = f"{BOE_DOC_BASE}{act_id}"
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
    current_dates: list[date] = []
    seen_keys: set[tuple[str, str, str, str, str]] = set()

    for line in lines:
        low = line.lower()
        found_dates: list[date] = []
        for dm in _DATE_ES_RE.finditer(line):
            day_i = int(dm.group(1))
            mon_i = _ES_MONTHS[dm.group(2).lower()]
            yr_i = int(dm.group(3)) if dm.group(3) else target_year
            if yr_i != target_year:
                continue
            try:
                found_dates.append(date(yr_i, mon_i, day_i))
            except ValueError:
                continue
        if found_dates:
            current_dates = found_dates

        roads = _ROAD_ES_RE.findall(line)
        tm = _TIME_RANGE_RE.search(line)
        if not roads or not tm or not current_dates:
            continue

        t_start = _norm_hm(tm.group(1), tm.group(2))
        t_end = _norm_hm(tm.group(3), tm.group(4))
        is_adr = any(k in low for k in ("mercancías peligrosas", "adr", "peligrosas"))

        for road in roads:
            if road.startswith("N-"):
                continue  # Highways A-*/AP-* focus
            for d in current_dates:
                key = (act_id, road, d.isoformat(), t_start, t_end)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                records.append(
                    BundleRestriction(
                        id=f"es_boe_{act_id}_{road}_{d.isoformat()}_{t_start.replace(':', '')}",
                        sourceId="boe",
                        country="ES",
                        region=territory_label,
                        roadNumber=road,
                        kmStart="-",
                        kmEnd="-",
                        direction="Conform rezoluției BOE",
                        dateIso=d.isoformat(),
                        endDateIso=d.isoformat(),
                        timeStart=t_start,
                        timeEnd=t_end,
                        timeZoneId="Europe/Madrid",
                        category="LEGAL_BAN",
                        closureScope="UNKNOWN",
                        severity="ADR_SPECIAL" if is_adr else "WINDOW_BAN",
                        vehicleCategory="ADR" if is_adr else "OVER_7_5_T",
                        massBasis="MAX_AUTHORIZED_MASS",
                        thresholdOperator="STRICTLY_GREATER",
                        thresholdKg=7500,
                        reason=f"Rezoluție oficială BOE ({act_id})",
                        summaryRo=f"Restricție oficială Spania ({territory_label}) pe {road}, {t_start}–{t_end}.",
                        originalTextVerbatim=line[:700],
                        exemptions="Consultați anexele și excepțiile (ATP / animale vii) din rezoluția oficială BOE.",
                        trailerConditions="Vehicule și ansambluri > 7.500 kg MMA.",
                        appliesToNetwork=False,
                        applicableRegions=[territory_label],
                        isAutonomousZone=is_autonomous,
                        actIdentifier=act_id,
                        baseActId=act_id,
                        modificationActId="",
                        legalReference=f"{act_id} ({territory_label})",
                        licenseName=BOE_LICENSE_NAME,
                        licenseUrl=BOE_LICENSE_URL,
                        attribution=BOE_ATTRIBUTION,
                        documentUrl=doc_url,
                        documentLocation="Anexo",
                        documentVersion=act_id,
                        publishedAtIso=published_iso or f"{target_year}-01-20",
                        modifiedAtIso=modified_iso or now_iso[:10],
                        lastVerifiedAtIso=now_iso,
                        validFromIso=f"{target_year}-01-01",
                        validUntilIso=f"{target_year}-12-31",
                        recurrenceRule="",
                        sourceLanguage="es",
                        coverageLimitation=(
                            "Zonă autonomă cu rezoluție proprie; verificați modificările ulterioare din BOE."
                            if is_autonomous
                            else "Rezoluția DGT nu acoperă complet competențele autonome (Catalonia, Țara Bascilor, Navarra)."
                        ),
                    )
                )

    return records


def _extract_boe_html_lines(doc_html: str) -> tuple[list[str], bool]:
    """Extract structured text lines from official BOE HTML (buscar/doc.php, allowed by robots.txt)."""
    is_derogated = "disposición derogada" in doc_html.lower() or "derogada por" in doc_html.lower()
    text_m = re.search(r'<div[^>]+id="textoxslt"[^>]*>(.*)</div>\s*<!--\s*#textoxslt', doc_html, re.S | re.I)
    body = text_m.group(1) if text_m else doc_html
    body = re.sub(r"<script[^>]*>.*?</script>|<style[^>]*>.*?</style>", " ", body, flags=re.S | re.I)

    # Collapse each <tr>...</tr> onto a single line (stripping inner <p> tags inside cells to spaces)
    def _flatten_row(match: re.Match[str]) -> str:
        inner = match.group(1)
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", inner, flags=re.S | re.I)
        if not cells:
            return "\n"
        cleaned_cells = [
            re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", cell))).strip()
            for cell in cells
        ]
        joined = " | ".join(c for c in cleaned_cells if c)
        return f"\n{joined}\n" if joined else "\n"

    body = re.sub(r"<tr[^>]*>(.*?)</tr>", _flatten_row, body, flags=re.S | re.I)
    body = re.sub(r"</?(?:p|caption|h[1-6]|li|div|br)\b[^>]*>", "\n", body, flags=re.I)
    plain = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
    lines = [re.sub(r"\s+", " ", ln).strip(" |") for ln in plain.splitlines()]
    return [ln for ln in lines if ln], is_derogated


def collect_es_boe(client: SafeHttpClient, target_year: int, now_iso: str) -> CollectorOutput:
    """Fetch official BOE document pages (buscar/doc.php — respects robots.txt) for Spain's 4 territories."""
    all_records: list[BundleRestriction] = []
    covered_months: set[str] = set()
    errors: list[str] = []

    for act_id, territory_label, _, is_autonomous in TERRITORY_ACTS_2026:
        if f"-{target_year}-" not in act_id:
            # Never blindly copy 2026 concrete-date decrees into a future year
            continue
        try:
            doc_res = client.get_bytes(
                f"{BOE_DOC_BASE}{act_id}",
                max_bytes=8 * 1024 * 1024,
            )
            doc_html = doc_res.body.decode("utf-8", errors="replace")
            lines, is_derogated = _extract_boe_html_lines(doc_html)
            if is_derogated:
                continue

            parsed = parse_boe_document_text(
                "\n".join(lines),
                act_id=act_id,
                territory_label=territory_label,
                is_autonomous=is_autonomous,
                target_year=target_year,
                now_iso=now_iso,
                published_iso=f"{target_year}-01-20",
                modified_iso=now_iso[:10],
                is_derogated=is_derogated,
            )
            all_records.extend(parsed)
            covered_months.update(r.dateIso[:7] for r in parsed)
        except Exception as exc:
            errors.append(f"{act_id}: {exc}")

    if not all_records and errors:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="boe",
                country="ES",
                displayName="ES BOE (DGT + Țara Bascilor + Navarra + Catalonia)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl="https://www.boe.es/",
                licenseName=BOE_LICENSE_NAME,
                attribution=BOE_ATTRIBUTION,
                coveredPeriod="",
                error="; ".join(errors)[:400],
            ),
            restrictions=[],
        )

    return CollectorOutput(
        status=BundleSourceStatus(
            sourceId="boe",
            country="ES",
            displayName="ES BOE (DGT + Țara Bascilor + Navarra + Catalonia)",
            status="AVAILABLE",
            recordCount=len(all_records),
            lastCheckedAtIso=now_iso,
            lastSuccessAtIso=now_iso,
            documentUrl=f"{BOE_DOC_BASE}BOE-A-{target_year}-1255",
            licenseName=BOE_LICENSE_NAME,
            attribution=BOE_ATTRIBUTION,
            coveredPeriod=f"ES BOE ({target_year})",
            coveredMonths=sorted(covered_months),
            limitation="Text consolidat informativ. Datele din anexele anuale nu se copiază automat în anul următor.",
            error="; ".join(errors)[:300] if errors else None,
        ),
        restrictions=all_records,
    )
