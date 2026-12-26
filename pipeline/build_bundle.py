"""Main TruckAlert weekly official rules bundle builder with per-source fail-closed merge."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from pipeline.collectors import CollectorOutput
from pipeline.collectors.cz_si_collector import collect_cz_esbirka, collect_si_pisrs
from pipeline.collectors.de_xml_collector import collect_de_ferienreise, collect_de_stvo
from pipeline.collectors.es_boe_collector import BoeOutput, collect_es_boe
from pipeline.collectors.fr_dila_collector import collect_fr_dila
from pipeline.collectors.it_mit_collector import collect_it_mit
from pipeline.collectors.nl_be_datex_collector import collect_be_flanders, collect_nl_ndw
from pipeline.http_security import SafeHttpClient
from pipeline.schema import (
    SCHEMA_VERSION,
    SUPPORTED_COUNTRIES_8,
    TARGET_MIN_INCLUSIVE_KG,
    BundleDocument,
    BundleRestriction,
    BundleSourceStatus,
    validate_bundle_dict,
    validate_restriction,
)

MAX_PUBLISHED_BUNDLE_BYTES = 5 * 1024 * 1024


def is_transition_window(now: datetime) -> bool:
    """Last 14 days of December: prepare deterministic permanent (DE/FR) early-January rules for next year."""
    return now.month == 12 and now.day >= 18


def load_previous_bundle(path: Path | None) -> tuple[dict[str, BundleSourceStatus], dict[str, list[BundleRestriction]]]:
    """Load previous published bundle for per-source fail-closed retention on transient upstream failures."""
    if path is None or not path.exists():
        return {}, {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        ok, _ = validate_bundle_dict(raw)
        if not ok:
            return {}, {}
        prev_sources: dict[str, BundleSourceStatus] = {}
        for s in raw.get("sources", []):
            st = BundleSourceStatus.from_dict(s)
            prev_sources[st.sourceId] = st
        prev_recs: dict[str, list[BundleRestriction]] = {}
        for r in raw.get("restrictions", []):
            rec = BundleRestriction.from_dict(r)
            prev_recs.setdefault(rec.sourceId, []).append(rec)
        return prev_sources, prev_recs
    except Exception:
        return {}, {}


def merge_collector_outputs(
    outputs: list[CollectorOutput],
    prev_sources: dict[str, BundleSourceStatus],
    prev_restrictions: dict[str, list[BundleRestriction]],
    today_iso: str,
    now_iso: str,
) -> tuple[list[BundleSourceStatus], list[BundleRestriction]]:
    """Validate fresh outputs and fall back per source to previously verified non-expired records on failure."""
    merged_sources: list[BundleSourceStatus] = []
    merged_restrictions: list[BundleRestriction] = []

    for out in outputs:
        src_id = out.status.sourceId
        if isinstance(out, BoeOutput) and out.failed_acts:
            # Keep successful territories fresh. Never revive a repealed or superseded act.
            previous = prev_sources.get(src_id)
            retained = [
                replace(r, dataStatus="STALE")
                for r in prev_restrictions.get(src_id, [])
                if previous is not None and r.sourceId == src_id and r.country == "ES"
                and r.baseActId in out.failed_acts and validate_restriction(r, today_iso)[0]
            ]
            fresh = [r for r in out.restrictions if validate_restriction(r, today_iso)[0]]
            combined = fresh + retained
            merged_sources.append(replace(
                out.status,
                status="STALE" if combined else "UNAVAILABLE",
                lastSuccessAtIso=previous.lastSuccessAtIso if previous and retained else "",
                coveredPeriod=out.status.coveredPeriod or (previous.coveredPeriod if previous and retained else ""),
                coveredMonths=sorted({r.dateIso[:7] for r in combined}),
                recordCount=len(combined),
                limitation="BOE · " + ", ".join(sorted(out.failed_acts)),
            ))
            merged_restrictions.extend(combined)
            continue
        if out.status.status == "AVAILABLE":
            valid_recs: list[BundleRestriction] = []
            for rec in out.restrictions:
                ok, _ = validate_restriction(rec, today_iso)
                if ok:
                    valid_recs.append(rec)
            out.status.recordCount = len(valid_recs)
            merged_sources.append(out.status)
            merged_restrictions.extend(valid_recs)
        else:
            # Fail-closed per source: keep previous valid non-expired records marked STALE
            prior_recs = [
                r for r in prev_restrictions.get(src_id, []) if validate_restriction(r, today_iso)[0]
            ]
            prior_status = prev_sources.get(src_id)
            if prior_recs and prior_status is not None:
                stale_status = BundleSourceStatus(
                    sourceId=src_id,
                    country=out.status.country,
                    displayName=out.status.displayName,
                    status="STALE",
                    recordCount=len(prior_recs),
                    lastCheckedAtIso=now_iso,
                    lastSuccessAtIso=prior_status.lastSuccessAtIso,
                    documentUrl=prior_status.documentUrl or out.status.documentUrl,
                    licenseName=prior_status.licenseName or out.status.licenseName,
                    attribution=prior_status.attribution or out.status.attribution,
                    coveredPeriod=prior_status.coveredPeriod,
                    coveredMonths=prior_status.coveredMonths,
                    limitation=prior_status.limitation,
                    error=out.status.error,
                )
                merged_sources.append(stale_status)
                merged_restrictions.extend(prior_recs)
            else:
                merged_sources.append(out.status)

    merged_restrictions.sort(key=lambda r: (r.dateIso, r.country, r.roadNumber, r.timeStart, r.id))
    return merged_sources, merged_restrictions


def _country_content_hash(
    country_sources: list[BundleSourceStatus],
    country_restrictions: list[BundleRestriction],
) -> str:
    """Deterministic SHA-256 over a country's actual restriction content (ignoring sync timestamps)."""
    canonical_restrictions = []
    for r in country_restrictions:
        d = r.to_dict()
        d.pop("lastVerifiedAtIso", None)
        canonical_restrictions.append(d)
    canonical_sources = [
        {
            "sourceId": s.sourceId,
            "status": s.status,
            "coveredPeriod": s.coveredPeriod,
            "coveredMonths": s.coveredMonths,
            "limitation": s.limitation,
            "error": s.error,
        }
        for s in sorted(country_sources, key=lambda x: x.sourceId)
    ]
    payload = json.dumps(
        {"sources": canonical_sources, "restrictions": canonical_restrictions},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def write_bundle_artifacts(doc: BundleDocument, out_dir: Path) -> dict[str, Any]:
    """Serialize, validate, hash, and atomically write rules-bundle.json, per-country JSONs, .sha256, and manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payload_dict = doc.to_dict()
    ok, reason = validate_bundle_dict(payload_dict)
    if not ok:
        raise ValueError(f"Bundle validation failed: {reason}")

    json_bytes = (json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(json_bytes) > MAX_PUBLISHED_BUNDLE_BYTES:
        raise ValueError(f"Bundle size {len(json_bytes)} exceeds cap {MAX_PUBLISHED_BUNDLE_BYTES}")

    digest = hashlib.sha256(json_bytes).hexdigest()
    bundle_path = out_dir / "rules-bundle.json"
    sha_path = out_dir / "rules-bundle.json.sha256"
    manifest_path = out_dir / "manifest.json"

    bundle_path.write_bytes(json_bytes)
    sha_path.write_text(f"{digest}  rules-bundle.json\n", encoding="ascii")

    countries_dir = out_dir / "countries"
    countries_dir.mkdir(parents=True, exist_ok=True)
    countries_manifest: dict[str, dict[str, Any]] = {}
    for country in SUPPORTED_COUNTRIES_8:
        c_sources = [s for s in doc.sources if s.country == country]
        c_restrictions = [r for r in doc.restrictions if r.country == country]
        c_payload = {
            "schemaVersion": doc.schemaVersion,
            "bundleId": f"{doc.bundleId}-{country}",
            "weekKey": doc.weekKey,
            "generatedAtIso": doc.generatedAtIso,
            "country": country,
            "supportedCountries": list(doc.supportedCountries),
            "targetMinMassKg": doc.targetMinMassKg,
            "sources": [s.to_dict() for s in c_sources],
            "restrictions": [r.to_dict() for r in c_restrictions],
        }
        c_bytes = (json.dumps(c_payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        c_sha = hashlib.sha256(c_bytes).hexdigest()
        c_content_hash = _country_content_hash(c_sources, c_restrictions)
        (countries_dir / f"{country}.json").write_bytes(c_bytes)
        countries_manifest[country] = {
            "path": f"countries/{country}.json",
            "sha256": c_sha,
            "contentHash": c_content_hash,
            "sizeBytes": len(c_bytes),
            "recordCount": len(c_restrictions),
        }

    counts_by_country = {c: countries_manifest[c]["recordCount"] for c in SUPPORTED_COUNTRIES_8}
    manifest = {
        "schemaVersion": doc.schemaVersion,
        "bundleId": doc.bundleId,
        "weekKey": doc.weekKey,
        "generatedAtIso": doc.generatedAtIso,
        "sha256": digest,
        "sizeBytes": len(json_bytes),
        "totalRestrictions": len(doc.restrictions),
        "countsByCountry": counts_by_country,
        "countries": countries_manifest,
        "sources": [
            {
                "sourceId": s.sourceId,
                "country": s.country,
                "status": s.status,
                "recordCount": s.recordCount,
                "lastSuccessAtIso": s.lastSuccessAtIso,
                "error": s.error,
            }
            for s in doc.sources
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def run_build(out_dir: Path, previous_bundle: Path | None = None, now_utc: datetime | None = None) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_iso = now.date().isoformat()
    target_year = now.year
    week_key = now.date().isoformat()

    client = SafeHttpClient()
    prev_sources, prev_recs = load_previous_bundle(previous_bundle)

    transition = is_transition_window(now)
    outputs = [
        collect_de_stvo(client, target_year, now_iso, include_next_year_january=transition),
        collect_de_ferienreise(client, target_year, now_iso),
        collect_fr_dila(client, target_year, now_iso, include_next_year_january=transition),
        collect_es_boe(client, target_year, now_iso),
        collect_it_mit(client, target_year, now_iso),
        collect_nl_ndw(client, now_iso),
        collect_be_flanders(client, now_iso),
        collect_cz_esbirka(client, target_year, now_iso),
        collect_si_pisrs(client, target_year, now_iso),
    ]

    sources, restrictions = merge_collector_outputs(outputs, prev_sources, prev_recs, today_iso, now_iso)
    available_or_stale = [s for s in sources if s.status in {"AVAILABLE", "STALE"}]
    if not available_or_stale:
        raise RuntimeError("Aborting bundle publish: zero sources available or retained in valid state")

    doc = BundleDocument(
        schemaVersion=SCHEMA_VERSION,
        bundleId=f"truckalert-eu8-{week_key}",
        weekKey=week_key,
        generatedAtIso=now_iso,
        supportedCountries=list(SUPPORTED_COUNTRIES_8),
        targetMinMassKg=TARGET_MIN_INCLUSIVE_KG,
        sources=sources,
        restrictions=restrictions,
    )
    return write_bundle_artifacts(doc, out_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build TruckAlert weekly official rules bundle")
    parser.add_argument("--out", required=True, help="Output directory (e.g. dist/bundle/v1)")
    parser.add_argument("--previous", default="", help="Optional path to previous rules-bundle.json")
    args = parser.parse_args()

    prev = Path(args.previous) if args.previous else None
    manifest = run_build(Path(args.out), previous_bundle=prev)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
