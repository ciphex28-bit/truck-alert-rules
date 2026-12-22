"""Schema definitions and strict validators for TruckAlert weekly rules bundles (v1)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
import re
from typing import Any
from urllib.parse import urlparse

SCHEMA_VERSION = 1
SUPPORTED_COUNTRIES_8: tuple[str, ...] = ("DE", "FR", "CZ", "ES", "IT", "NL", "BE", "SI")
SUPPORTED_COUNTRIES_SET: frozenset[str] = frozenset(SUPPORTED_COUNTRIES_8)
TARGET_MIN_INCLUSIVE_KG = 7500

ALLOWED_OFFICIAL_HOSTS: frozenset[str] = frozenset(
    {
        # Spain (ES)
        "www.dgt.es",
        "dgt.es",
        "www.boe.es",
        "boe.es",
        "nap.dgt.es",
        # France (FR)
        "www.legifrance.gouv.fr",
        "legifrance.gouv.fr",
        "echanges.dila.gouv.fr",
        "www.data.gouv.fr",
        "data.gouv.fr",
        "transport.data.gouv.fr",
        "www.bison-fute.gouv.fr",
        "bison-fute.gouv.fr",
        "www1.bison-fute.gouv.fr",
        "tipi.bison-fute.gouv.fr",
        # Germany (DE)
        "www.gesetze-im-internet.de",
        "gesetze-im-internet.de",
        "www.recht.bund.de",
        "verkehr.autobahn.de",
        # Italy (IT)
        "www.mit.gov.it",
        "mit.gov.it",
        "www.gazzettaufficiale.it",
        "www.cciss.it",
        "cciss.it",
        # Netherlands (NL)
        "opendata.ndw.nu",
        "docs.ndw.nu",
        # Slovenia (SI)
        "promet.si",
        "www.promet.si",
        "www.nap.si",
        "nap.si",
        "www.dars.si",
        "dars.si",
        "pisrs.si",
        "www.pisrs.si",
        "podatki.gov.si",
        # Czechia (CZ) — official e-Sbírka & MDČR/ŘSD only (private ZakonyProLidi PROHIBITED)
        "e-sbirka.gov.cz",
        "www.e-sbirka.cz",
        "opendata.eselpoint.cz",
        "data.gov.cz",
        "md.gov.cz",
        "www.mdcr.cz",
        "registr.dopravniinfo.cz",
        "mobilitydata.rsd.cz",
        "dopravniinfo.cz",
        # Belgium (BE)
        "www.verkeerscentrum.be",
        "verkeerscentrum.be",
        "www.vlaanderen.be",
        "transportdata.be",
        "www.transportdata.be",
        "trafiroutes.wallonie.be",
    }
)

VALID_CATEGORIES = frozenset({"LEGAL_BAN", "SEASONAL_BAN", "PLANNED_CLOSURE"})
VALID_CLOSURE_SCOPES = frozenset({"FULL_ROAD", "CARRIAGEWAY", "UNKNOWN"})
VALID_SEVERITIES = frozenset({"FULL_BAN", "WINDOW_BAN", "ADR_SPECIAL"})
VALID_VEHICLE_SCOPES = frozenset({"OVER_7_5_T", "ADR", "ALL_HEAVY"})
VALID_MASS_BASIS = frozenset(
    {
        "MAX_AUTHORIZED_MASS",
        "ACTUAL_MASS",
        "COMBINATION_MASS",
        "AXLE_MASS",
        "TRAILER_COMBINATION",
        "ALL_VEHICLES_CLOSURE",
        "UNKNOWN",
    }
)
VALID_OPERATORS = frozenset(
    {
        "STRICTLY_GREATER",
        "GREATER_OR_EQUAL",
        "ANY_WITH_TRAILER",
        "ALL_VEHICLES",
        "UNKNOWN",
    }
)

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_HM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")

_ES_MOTORWAY_RE = re.compile(r"^(AP|A)-\d{1,3}[A-Z]?$")
_EU_A_MOTORWAY_RE = re.compile(r"^A\d{1,3}[A-Z]?$")
_BE_MOTORWAY_RE = re.compile(r"^(E\d{2,3}|R\d{1,2}|A\d{1,3})$")
_CZ_MOTORWAY_RE = re.compile(r"^D\d{1,2}$")
_SI_MOTORWAY_RE = re.compile(r"^[AH]\d{1,2}$")


def is_motorway_code(country: str, road_number: str) -> bool:
    """Strict motorway-only road code check across all 8 supported countries."""
    code = (road_number or "").strip().upper()
    if not code:
        return False
    c = (country or "").strip().upper()
    if c == "ES":
        return bool(_ES_MOTORWAY_RE.fullmatch(code))
    if c in {"DE", "FR", "IT", "NL"}:
        return bool(_EU_A_MOTORWAY_RE.fullmatch(code))
    if c == "BE":
        return bool(_BE_MOTORWAY_RE.fullmatch(code))
    if c == "CZ":
        return bool(_CZ_MOTORWAY_RE.fullmatch(code))
    if c == "SI":
        return bool(_SI_MOTORWAY_RE.fullmatch(code))
    return False


def is_allowed_highway_or_network(country: str, road_number: str, applies_to_network: bool) -> bool:
    """Allow explicit motorway codes or network-wide statutory motorway bans only."""
    return bool(applies_to_network) or is_motorway_code(country, road_number)


def _is_strict_int(value: Any) -> bool:
    """True only for non-bool ints (Python bool subclasses int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_official_https_url(url: str) -> bool:
    """Validate that a URL is strict HTTPS on port 443 with no credentials and an allowlisted official host."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and port != 443:
        return False
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_OFFICIAL_HOSTS


def is_mass_in_target_audience(mass_kg: int) -> bool:
    """Inclusive >= 7,500 kg check; vehicles under 7,500 kg are excluded."""
    if not _is_strict_int(mass_kg):
        return False
    return mass_kg >= TARGET_MIN_INCLUSIVE_KG


@dataclass(frozen=True)
class BundleRestriction:
    id: str
    sourceId: str
    country: str
    region: str
    roadNumber: str
    kmStart: str
    kmEnd: str
    direction: str
    dateIso: str
    endDateIso: str
    timeStart: str
    timeEnd: str
    timeZoneId: str
    category: str
    closureScope: str
    severity: str
    vehicleCategory: str
    massBasis: str
    thresholdOperator: str
    thresholdKg: int | None
    reason: str
    summaryRo: str
    originalTextVerbatim: str
    exemptions: str
    trailerConditions: str
    appliesToNetwork: bool
    applicableRegions: list[str]
    isAutonomousZone: bool
    actIdentifier: str
    baseActId: str
    modificationActId: str
    legalReference: str
    licenseName: str
    licenseUrl: str
    attribution: str
    documentUrl: str
    documentLocation: str
    documentVersion: str
    publishedAtIso: str
    modifiedAtIso: str
    lastVerifiedAtIso: str
    validFromIso: str
    validUntilIso: str
    recurrenceRule: str
    sourceLanguage: str
    coverageLimitation: str
    isUnofficialTranslation: bool = True
    dataStatus: str = "OFFICIAL"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BundleRestriction:
        return cls(
            id=str(raw["id"]),
            sourceId=str(raw["sourceId"]),
            country=str(raw["country"]).upper(),
            region=str(raw.get("region", "")),
            roadNumber=str(raw["roadNumber"]),
            kmStart=str(raw.get("kmStart", "-")),
            kmEnd=str(raw.get("kmEnd", "-")),
            direction=str(raw.get("direction", "Ambele sensuri")),
            dateIso=str(raw["dateIso"]),
            endDateIso=str(raw.get("endDateIso", raw["dateIso"])),
            timeStart=str(raw["timeStart"]),
            timeEnd=str(raw["timeEnd"]),
            timeZoneId=str(raw["timeZoneId"]),
            category=str(raw["category"]),
            closureScope=str(raw.get("closureScope", "UNKNOWN")),
            severity=str(raw["severity"]),
            vehicleCategory=str(raw["vehicleCategory"]),
            massBasis=str(raw.get("massBasis", "MAX_AUTHORIZED_MASS")),
            thresholdOperator=str(raw.get("thresholdOperator", "STRICTLY_GREATER")),
            thresholdKg=raw.get("thresholdKg") if _is_strict_int(raw.get("thresholdKg")) else None,
            reason=str(raw.get("reason", "")),
            summaryRo=str(raw.get("summaryRo", "")),
            originalTextVerbatim=str(raw.get("originalTextVerbatim", "")),
            exemptions=str(raw.get("exemptions", "")),
            trailerConditions=str(raw.get("trailerConditions", "")),
            appliesToNetwork=bool(raw.get("appliesToNetwork", False)),
            applicableRegions=[str(x) for x in raw.get("applicableRegions", [])],
            isAutonomousZone=bool(raw.get("isAutonomousZone", False)),
            actIdentifier=str(raw.get("actIdentifier", "")),
            baseActId=str(raw.get("baseActId", "")),
            modificationActId=str(raw.get("modificationActId", "")),
            legalReference=str(raw.get("legalReference", "")),
            licenseName=str(raw.get("licenseName", "")),
            licenseUrl=str(raw.get("licenseUrl", "")),
            attribution=str(raw.get("attribution", "")),
            documentUrl=str(raw["documentUrl"]),
            documentLocation=str(raw.get("documentLocation", "")),
            documentVersion=str(raw.get("documentVersion", "")),
            publishedAtIso=str(raw.get("publishedAtIso", "")),
            modifiedAtIso=str(raw.get("modifiedAtIso", "")),
            lastVerifiedAtIso=str(raw.get("lastVerifiedAtIso", "")),
            validFromIso=str(raw.get("validFromIso", "")),
            validUntilIso=str(raw.get("validUntilIso", "")),
            recurrenceRule=str(raw.get("recurrenceRule", "")),
            sourceLanguage=str(raw.get("sourceLanguage", "en")),
            coverageLimitation=str(raw.get("coverageLimitation", "")),
            isUnofficialTranslation=bool(raw.get("isUnofficialTranslation", True)),
            dataStatus=str(raw.get("dataStatus", "OFFICIAL")),
        )


@dataclass
class BundleSourceStatus:
    sourceId: str
    country: str
    displayName: str
    status: str  # AVAILABLE | STALE | MANUAL_ONLY | UNAVAILABLE
    recordCount: int
    lastCheckedAtIso: str
    lastSuccessAtIso: str
    documentUrl: str
    licenseName: str
    attribution: str
    coveredPeriod: str
    coveredMonths: list[str] = field(default_factory=list)
    limitation: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BundleSourceStatus:
        return cls(
            sourceId=str(raw["sourceId"]),
            country=str(raw["country"]).upper(),
            displayName=str(raw.get("displayName", raw["sourceId"])),
            status=str(raw.get("status", "UNAVAILABLE")),
            recordCount=int(raw.get("recordCount", 0)) if _is_strict_int(raw.get("recordCount", 0)) else 0,
            lastCheckedAtIso=str(raw.get("lastCheckedAtIso", "")),
            lastSuccessAtIso=str(raw.get("lastSuccessAtIso", "")),
            documentUrl=str(raw.get("documentUrl", "")),
            licenseName=str(raw.get("licenseName", "")),
            attribution=str(raw.get("attribution", "")),
            coveredPeriod=str(raw.get("coveredPeriod", "")),
            coveredMonths=[str(m) for m in raw.get("coveredMonths", [])],
            limitation=str(raw.get("limitation", "")),
            error=str(raw["error"]) if raw.get("error") is not None else None,
        )


@dataclass
class BundleDocument:
    schemaVersion: int
    bundleId: str
    weekKey: str
    generatedAtIso: str
    supportedCountries: list[str]
    targetMinMassKg: int
    sources: list[BundleSourceStatus]
    restrictions: list[BundleRestriction]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schemaVersion,
            "bundleId": self.bundleId,
            "weekKey": self.weekKey,
            "generatedAtIso": self.generatedAtIso,
            "supportedCountries": list(self.supportedCountries),
            "targetMinMassKg": self.targetMinMassKg,
            "sources": [s.to_dict() for s in self.sources],
            "restrictions": [r.to_dict() for r in self.restrictions],
        }


def validate_restriction(rec: BundleRestriction, today_iso: str) -> tuple[bool, str]:
    """Validate a single restriction record against TruckAlert v2.1 safety & scope invariants."""
    if not rec.id.strip() or not rec.sourceId.strip():
        return False, "missing id or sourceId"
    if rec.country not in SUPPORTED_COUNTRIES_SET:
        return False, f"unsupported country {rec.country}"
    if not is_allowed_highway_or_network(rec.country, rec.roadNumber, rec.appliesToNetwork):
        return False, f"non-highway roadNumber {rec.roadNumber}"
    if rec.dataStatus.upper() in {"WITHDRAWN", "REVOKED"}:
        return False, f"dataStatus={rec.dataStatus}"
    if rec.category not in VALID_CATEGORIES:
        return False, f"invalid category {rec.category}"
    if rec.severity not in VALID_SEVERITIES:
        return False, f"invalid severity {rec.severity}"
    if rec.vehicleCategory not in VALID_VEHICLE_SCOPES:
        return False, f"invalid vehicleCategory {rec.vehicleCategory}"
    if rec.massBasis not in VALID_MASS_BASIS:
        return False, f"invalid massBasis {rec.massBasis}"
    if rec.thresholdOperator not in VALID_OPERATORS:
        return False, f"invalid thresholdOperator {rec.thresholdOperator}"
    if rec.category == "PLANNED_CLOSURE" and rec.closureScope not in {"FULL_ROAD", "CARRIAGEWAY"}:
        return False, f"closureScope {rec.closureScope} is not full road or carriageway"
    if not ISO_DATE_RE.match(rec.dateIso) or not ISO_DATE_RE.match(rec.endDateIso):
        return False, f"invalid ISO date {rec.dateIso}..{rec.endDateIso}"
    try:
        start_d = date.fromisoformat(rec.dateIso)
        end_d = date.fromisoformat(rec.endDateIso)
        today_d = date.fromisoformat(today_iso)
    except ValueError as exc:
        return False, f"unparseable date: {exc}"
    if end_d < start_d:
        return False, "endDateIso before dateIso"
    if rec.validUntilIso and ISO_DATE_RE.match(rec.validUntilIso):
        try:
            if date.fromisoformat(rec.validUntilIso) < today_d:
                return False, "expired validUntilIso"
        except ValueError:
            return False, "invalid validUntilIso"
    if not TIME_HM_RE.match(rec.timeStart) or not TIME_HM_RE.match(rec.timeEnd):
        return False, f"invalid time window {rec.timeStart}..{rec.timeEnd}"
    if not is_official_https_url(rec.documentUrl):
        return False, f"documentUrl not in official HTTPS allowlist: {rec.documentUrl}"
    if rec.thresholdKg is not None and (
        not _is_strict_int(rec.thresholdKg) or rec.thresholdKg < TARGET_MIN_INCLUSIVE_KG
    ):
        return False, f"invalid or sub-7.5t thresholdKg {rec.thresholdKg}"
    if not rec.attribution.strip():
        return False, "missing mandatory attribution"
    return True, "ok"


def validate_bundle_dict(data: dict[str, Any]) -> tuple[bool, str]:
    """Validate top-level serialized bundle integrity before publishing."""
    if not isinstance(data, dict):
        return False, "bundle root must be object"
    if not _is_strict_int(data.get("schemaVersion")) or data.get("schemaVersion") != SCHEMA_VERSION:
        return False, "invalid schemaVersion"
    if not _is_strict_int(data.get("targetMinMassKg")) or data.get("targetMinMassKg") != TARGET_MIN_INCLUSIVE_KG:
        return False, "invalid targetMinMassKg"
    countries = data.get("supportedCountries")
    if not isinstance(countries, list) or set(countries) != SUPPORTED_COUNTRIES_SET:
        return False, "supportedCountries must match exact 8 EU countries"
    sources = data.get("sources")
    restrictions = data.get("restrictions")
    if not isinstance(sources, list) or not isinstance(restrictions, list):
        return False, "sources and restrictions must be lists"
    return True, "ok"
