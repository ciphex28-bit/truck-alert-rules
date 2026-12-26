"""Italy (IT) official MIT annual decree PDF collector (CC BY 3.0 Italia)."""

from __future__ import annotations

from datetime import date
import io
import re

from pipeline.collectors import CollectorOutput
from pipeline.http_security import SafeHttpClient
from pipeline.schema import BundleRestriction, BundleSourceStatus

MIT_2026_PDF_URL = (
    "https://www.mit.gov.it/nfsmitgov/files/media/normativa/2026-01/"
    "DM_325.12-12-2025%20calendario%20mezzi%20pesanti%202026.pdf"
)
MIT_NODE_URL = "https://www.mit.gov.it/node/21666"
LICENSE_NAME_IT = "CC BY 3.0 Italia (MIT — Legge 633/1941 art. 5)"
LICENSE_URL_IT = "https://creativecommons.org/licenses/by/3.0/it/"
ATTRIBUTION_IT = (
    "Ministero delle Infrastrutture e dei Trasporti (MIT — D.M. 325/2025) — "
    "CC BY 3.0 Italia (adaptare și rezumat neoficial TruckAlert)"
)
EXEMPTIONS_IT = (
    "Derogări conform D.M. MIT: +4h intrare / -4h ieșire transport internațional cu documente de frontieră, "
    "transport combinat, mărfuri perisabile ATP, animale vii."
)

_IT_MONTHS: dict[str, int] = {
    "gennaio": 1,
    "febbraio": 2,
    "marzo": 3,
    "aprile": 4,
    "maggio": 5,
    "giugno": 6,
    "luglio": 7,
    "agosto": 8,
    "settembre": 9,
    "ottobre": 10,
    "novembre": 11,
    "dicembre": 12,
}

_ROW_MONTH_FIRST = re.compile(
    r"\b(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)\s+"
    r"(\d{1,2})\b[^\n]{0,40}?(\d{1,2})[.:](\d{2})\s*(?:-|–|alle|\s)\s*(\d{1,2})[.:](\d{2})",
    re.IGNORECASE,
)
_ROW_DAY_FIRST = re.compile(
    r"\b(\d{1,2})\s+(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)"
    r"\b[^\n]{0,40}?(\d{1,2})[.:](\d{2})\s*(?:-|–|alle|\s)\s*(\d{1,2})[.:](\d{2})",
    re.IGNORECASE,
)
_ROW_UNDER_MONTH_HEADER = re.compile(
    r"\b(\d{1,2})\s+(?:luned[ìi]|marted[ìi]|mercoled[ìi]|gioved[ìi]|venerd[ìi]|sabato|domenica)\b"
    r"[^\n]{0,30}?(\d{1,2})[.:](\d{2})\s*(?:-|–|alle|\s)\s*(\d{1,2})[.:](\d{2})",
    re.IGNORECASE,
)


def _normalize_pdf_kerning(line: str) -> str:
    """Fix common pypdf intra-word kerning splits in MIT decrees (e.g. 'GE NNAIO', '16 :00', '202 6')."""
    s = re.sub(r"\s+", " ", line).strip()
    s = re.sub(r"(\d)\s*:\s*(\d)", r"\1:\2", s)
    s = re.sub(r"\b(20\d)\s+(\d)\b", r"\1\2", s)
    # Collapse spaces inside known Italian month / weekday tokens
    for word in (
        "anno",
        "allegato",
        "calendario",
        "gennaio",
        "febbraio",
        "marzo",
        "aprile",
        "maggio",
        "giugno",
        "luglio",
        "agosto",
        "settembre",
        "ottobre",
        "novembre",
        "dicembre",
        "domenica",
        "sabato",
        "lunedì",
        "martedì",
        "mercoledì",
        "giovedì",
        "venerdì",
    ):
        spaced = r"\s*".join(re.escape(ch) for ch in word)
        s = re.sub(rf"\b{spaced}\b", word, s, flags=re.IGNORECASE)
    return s


def detect_it_decree_year(text: str, source_url: str) -> int | None:
    norm = _normalize_pdf_kerning(text)
    for m in re.finditer(r"(?:calendario|anno|divieti|pesanti)[^\d]{0,20}(20\d{2})", norm, re.IGNORECASE):
        return int(m.group(1))
    m_url = re.search(r"(20\d{2})\.pdf", source_url)
    return int(m_url.group(1)) if m_url else None


def parse_mit_decree_text(text: str, target_year: int, doc_url: str, now_iso: str) -> list[BundleRestriction]:
    """Parse Annex A dated rows from official MIT ministerial decree text for exact target_year."""
    detected_year = detect_it_decree_year(text, doc_url)
    if detected_year is not None and detected_year != target_year:
        # Never blindly copy a decree into a different calendar year
        return []

    records: list[BundleRestriction] = []
    seen: set[tuple[str, str, str]] = set()
    current_month: int | None = None

    for line in text.splitlines():
        clean = _normalize_pdf_kerning(line)
        if not clean:
            continue

        # Update section month header when a month name appears (e.g. "GENNAIO" or "GENNAIO 1 giovedì 09:00 22:00")
        for m_name, m_idx in _IT_MONTHS.items():
            if re.search(rf"\b{m_name}\b", clean, re.IGNORECASE):
                current_month = m_idx
                break

        m1 = _ROW_MONTH_FIRST.search(clean)
        m2 = _ROW_DAY_FIRST.search(clean) if not m1 else None
        m3 = _ROW_UNDER_MONTH_HEADER.search(clean) if (not m1 and not m2 and current_month is not None) else None
        if m1:
            mon_i = _IT_MONTHS[m1.group(1).lower()]
            day_i = int(m1.group(2))
            sh, sm, eh, em = int(m1.group(3)), int(m1.group(4)), int(m1.group(5)), int(m1.group(6))
        elif m2:
            day_i = int(m2.group(1))
            mon_i = _IT_MONTHS[m2.group(2).lower()]
            sh, sm, eh, em = int(m2.group(3)), int(m2.group(4)), int(m2.group(5)), int(m2.group(6))
        elif m3 and current_month is not None:
            mon_i = current_month
            day_i = int(m3.group(1))
            sh, sm, eh, em = int(m3.group(2)), int(m3.group(3)), int(m3.group(4)), int(m3.group(5))
        else:
            continue

        try:
            d = date(target_year, mon_i, day_i)
        except ValueError:
            continue

        t_start = f"{max(0, min(23, sh)):02d}:{max(0, min(59, sm)):02d}"
        t_end = "24:00" if (eh == 24 and em == 0) else f"{max(0, min(23, eh)):02d}:{max(0, min(59, em)):02d}"
        key = (d.isoformat(), t_start, t_end)
        if key in seen:
            continue
        seen.add(key)

        records.append(
            BundleRestriction(
                id=f"it_mit_{d.isoformat()}_{t_start.replace(':', '')}",
                sourceId="it_mit_decree",
                country="IT",
                region="Italia (Rețea Extraurbană)",
                roadNumber="Rețea Italia",
                kmStart="-",
                kmEnd="-",
                direction="Ambele sensuri",
                dateIso=d.isoformat(),
                endDateIso=d.isoformat(),
                timeStart=t_start,
                timeEnd=t_end,
                timeZoneId="Europe/Rome",
                category="LEGAL_BAN",
                closureScope="UNKNOWN",
                severity="FULL_BAN" if (eh - sh >= 12) else "WINDOW_BAN",
                vehicleCategory="OVER_7_5_T",
                massBasis="MAX_AUTHORIZED_MASS",
                thresholdOperator="STRICTLY_GREATER",
                thresholdKg=7500,
                reason=f"Calendario divieti MIT {target_year} ({t_start}–{t_end})",
                summaryRo=f"Interdicție circulație camioane > 7,5 t în Italia ({t_start}–{t_end}), conform D.M. MIT {target_year}.",
                originalTextVerbatim=clean[:700],
                exemptions=EXEMPTIONS_IT,
                trailerConditions="Vehicule și ansambluri de transport marfă > 7,5 t MMA.",
                appliesToNetwork=True,
                applicableRegions=["Italia"],
                isAutonomousZone=False,
                actIdentifier=f"D.M. MIT 325 ({target_year})" if target_year == 2026 else f"D.M. MIT ({target_year})",
                baseActId="D.M. MIT 325/2025" if target_year == 2026 else "D.M. MIT (decret verificat din PDF)",
                modificationActId="",
                legalReference="Codice della Strada art. 6 c. 1 — D.M. MIT (Allegato A)",
                licenseName=LICENSE_NAME_IT,
                licenseUrl=LICENSE_URL_IT,
                attribution=ATTRIBUTION_IT,
                documentUrl=doc_url,
                documentLocation="Allegato A",
                documentVersion=f"MIT-{target_year}",
                publishedAtIso=f"{target_year - 1}-12-12" if target_year == 2026 else now_iso[:10],
                modifiedAtIso=now_iso[:10],
                lastVerifiedAtIso=now_iso,
                validFromIso=f"{target_year}-01-01",
                validUntilIso=f"{target_year}-12-31",
                recurrenceRule="",
                sourceLanguage="it",
                coverageLimitation="Se aplică drumurilor extraurbane; verificați eventualele modificări ulterioare din Gazzetta Ufficiale.",
            )
        )
    return records


def extract_pdf_text(pdf_bytes: bytes) -> str:
    if len(pdf_bytes) < 5 or not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Downloaded MIT document does not start with %PDF signature")
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("pypdf is required to parse Italian MIT PDF decrees") from exc
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def collect_it_mit(client: SafeHttpClient, target_year: int, now_iso: str) -> CollectorOutput:
    try:
        pdf_url = MIT_2026_PDF_URL if target_year == 2026 else MIT_NODE_URL
        if target_year != 2026:
            # Never copy 2026 decree into another year without discovering that year's PDF
            node_res = client.get_bytes(MIT_NODE_URL, max_bytes=3 * 1024 * 1024)
            html = node_res.body.decode("utf-8", errors="replace")
            m = re.search(rf'href="([^"]*{target_year}[^"]*\.pdf)"', html, re.IGNORECASE)
            if not m:
                raise ValueError(f"No official MIT PDF decree found yet for {target_year}")
            href = m.group(1)
            pdf_url = href if href.startswith("https://") else f"https://www.mit.gov.it{href}"

        res = client.get_bytes(pdf_url, max_bytes=15 * 1024 * 1024)
        text = extract_pdf_text(res.body)
        records = parse_mit_decree_text(text, target_year, pdf_url, now_iso)
        if not records:
            raise ValueError(f"MIT PDF parsed 0 Annex A entries for {target_year}")
        months = sorted({r.dateIso[:7] for r in records})
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="it_mit_decree",
                country="IT",
                displayName=f"IT MIT — Calendario Divieti {target_year} (PDF)",
                status="AVAILABLE",
                recordCount=len(records),
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso=now_iso,
                documentUrl=pdf_url,
                licenseName=LICENSE_NAME_IT,
                attribution=ATTRIBUTION_IT,
                coveredPeriod=f"IT MIT ({target_year})",
                coveredMonths=months,
                limitation="Calendarul anual depinde de decretul publicat de MIT și nu se copiază în anul următor.",
            ),
            restrictions=records,
        )
    except Exception as exc:
        return CollectorOutput(
            status=BundleSourceStatus(
                sourceId="it_mit_decree",
                country="IT",
                displayName=f"IT MIT — Calendario Divieti {target_year} (PDF)",
                status="UNAVAILABLE",
                recordCount=0,
                lastCheckedAtIso=now_iso,
                lastSuccessAtIso="",
                documentUrl=MIT_NODE_URL,
                licenseName=LICENSE_NAME_IT,
                attribution=ATTRIBUTION_IT,
                coveredPeriod="",
                error=str(exc),
            ),
            restrictions=[],
        )
