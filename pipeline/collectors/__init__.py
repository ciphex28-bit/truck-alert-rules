"""Official per-country collectors for TruckAlert weekly rules bundles (8 EU countries)."""

from __future__ import annotations

from dataclasses import dataclass

from pipeline.schema import BundleRestriction, BundleSourceStatus


@dataclass
class CollectorOutput:
    status: BundleSourceStatus
    restrictions: list[BundleRestriction]
