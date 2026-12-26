"""Contract Python <-> Android (schemaVersion=1) and 2027 fail-closed simulation tests."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from pipeline.build_bundle import is_transition_window, write_bundle_artifacts
from pipeline.collectors.de_xml_collector import collect_de_stvo
from pipeline.collectors.fr_dila_collector import build_fr_records, collect_fr_dila
from pipeline.collectors.it_mit_collector import parse_mit_decree_text
from pipeline.collectors.nl_be_datex_collector import _BE_ROAD_RE, _NL_ROAD_RE, parse_datex_full_closures
from pipeline.http_security import FetchResult
from pipeline.schema import (
    BundleDocument,
    BundleRestriction,
    BundleSourceStatus,
    validate_bundle_dict,
    validate_restriction,
)


def _rec(**overrides):
    base = {
        "id": "de_stvo30_2027-01-03",
        "sourceId": "de_stvo_30",
        "country": "DE",
        "region": "Germania",
        "roadNumber": "Rețea Germania",
        "kmStart": "-",
        "kmEnd": "-",
        "direction": "Ambele sensuri",
        "dateIso": "2027-01-03",
        "endDateIso": "2027-01-03",
        "timeStart": "00:00",
        "timeEnd": "22:00",
        "timeZoneId": "Europe/Berlin",
        "category": "LEGAL_BAN",
        "closureScope": "UNKNOWN",
        "severity": "FULL_BAN",
        "vehicleCategory": "OVER_7_5_T",
        "massBasis": "MAX_AUTHORIZED_MASS",
        "thresholdOperator": "STRICTLY_GREATER",
        "thresholdKg": 7500,
        "reason": "Duminică 2027",
        "summaryRo": "Interdicție Germania 2027.",
        "originalTextVerbatim": "StVO § 30",
        "exemptions": "",
        "trailerConditions": "",
        "appliesToNetwork": True,
        "applicableRegions": ["Germania"],
        "isAutonomousZone": False,
        "actIdentifier": "StVO § 30",
        "baseActId": "StVO 2013",
        "modificationActId": "",
        "legalReference": "StVO § 30",
        "licenseName": "§ 5 Abs. 1 UrhG",
        "licenseUrl": "https://www.gesetze-im-internet.de/urhg/__5.html",
        "attribution": "BMJ",
        "documentUrl": "https://www.gesetze-im-internet.de/stvo_2013/__30.html",
        "documentLocation": "§ 30",
        "documentVersion": "2027",
        "publishedAtIso": "2013-03-06",
        "modifiedAtIso": "2027-01-01",
        "lastVerifiedAtIso": "2027-01-01T02:00:00Z",
        "validFromIso": "2027-01-01",
        "validUntilIso": "2027-12-31",
        "recurrenceRule": "",
        "sourceLanguage": "de",
        "coverageLimitation": "",
    }
    base.update(overrides)
    return BundleRestriction(**base)


class _StubClient:
    def __init__(self, payload: bytes, url: str) -> None:
        self.payload = payload
        self.url = url
        self.calls = 0

    def get_bytes(self, url: str, **_kwargs) -> FetchResult:
        self.calls += 1
        return FetchResult(
            status_code=200,
            final_url=url,
            content_type="application/octet-stream",
            etag=None,
            last_modified=None,
            body=self.payload,
            sha256=hashlib.sha256(self.payload).hexdigest(),
        )


class Contract2027Tests(unittest.TestCase):
    def test_bundle_contract_schema1_roundtrip(self):
        status = BundleSourceStatus(
            sourceId="de_stvo_30",
            country="DE",
            displayName="DE StVO",
            status="AVAILABLE",
            recordCount=1,
            lastCheckedAtIso="2027-01-01T02:00:00Z",
            lastSuccessAtIso="2027-01-01T02:00:00Z",
            documentUrl="https://www.gesetze-im-internet.de/stvo_2013/__30.html",
            licenseName="§ 5 Abs. 1 UrhG",
            attribution="BMJ",
            coveredPeriod="DE StVO (2027)",
            coveredMonths=["2027-01"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            doc = BundleDocument(
                schemaVersion=1,
                bundleId="truckalert-eu8-2027-01-01",
                weekKey="2027-01-01",
                generatedAtIso="2027-01-01T02:00:00Z",
                supportedCountries=["DE", "FR", "CZ", "ES", "IT", "NL", "BE", "SI"],
                targetMinMassKg=7500,
                sources=[status],
                restrictions=[_rec()],
            )
            manifest = write_bundle_artifacts(doc, Path(tmp))
            bundle = json.loads(Path(tmp, "rules-bundle.json").read_text(encoding="utf-8"))
            self.assertTrue(validate_bundle_dict(bundle)[0], bundle)
            self.assertEqual(bundle["schemaVersion"], 1)
            self.assertEqual(bundle["targetMinMassKg"], 7500)
            self.assertEqual(len(bundle["restrictions"]), 1)

            # Validate deserialized JSON round-trip (not a fresh fixture)
            deserialized = BundleRestriction.from_dict(bundle["restrictions"][0])
            ok, reason = validate_restriction(deserialized, "2027-01-01")
            self.assertTrue(ok, reason)

            self.assertEqual(manifest["schemaVersion"], 1)
            self.assertEqual(manifest["totalRestrictions"], 1)
            sha_file = Path(tmp, "rules-bundle.json.sha256").read_text(encoding="ascii").split()[0]
            self.assertEqual(sha_file, hashlib.sha256(Path(tmp, "rules-bundle.json").read_bytes()).hexdigest())

    def test_transition_window_and_single_fetch_early_january(self):
        self.assertTrue(is_transition_window(datetime(2026, 12, 18, tzinfo=timezone.utc)))
        self.assertTrue(is_transition_window(datetime(2026, 12, 31, tzinfo=timezone.utc)))
        self.assertFalse(is_transition_window(datetime(2026, 12, 17, tzinfo=timezone.utc)))
        self.assertFalse(is_transition_window(datetime(2027, 1, 1, tzinfo=timezone.utc)))

        stvo_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?><dokumente><norm>'
            b"<metadaten><ausfertigung-datum>2013-03-06</ausfertigung-datum><enbez>\xc2\xa7 30</enbez></metadaten>"
            b"<textdaten><text><Content><P>An Sonntagen und Feiertagen in der Zeit von 0 bis 22 Uhr "
            b"Lastkraftwagen ueber 7,5 t sowie Anhaenger hinter Lastkraftwagen. "
            b"Fronleichnam, Reformationstag, Allerheiligen.</P></Content></text></textdaten>"
            b"</norm></dokumente>"
        )
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("stvo.xml", stvo_xml)
        de_client = _StubClient(zip_buf.getvalue(), "https://www.gesetze-im-internet.de/stvo_2013/xml.zip")
        de_out = collect_de_stvo(de_client, 2026, "2026-12-26T02:00:00Z", include_next_year_january=True)  # type: ignore[arg-type]
        self.assertEqual(de_client.calls, 1)
        self.assertEqual(de_out.status.status, "AVAILABLE")
        self.assertIn("2027-01", de_out.status.coveredMonths)
        jan_de = [r for r in de_out.restrictions if r.dateIso.startswith("2027-01")]
        self.assertGreaterEqual(len(jan_de), 5)
        self.assertTrue(all(validate_restriction(r, "2026-12-26")[0] for r in de_out.restrictions))

        fr_html = (
            "<html><body>Arrêté du 16 avril 2021 véhicules de plus de 7,5 t PTAC "
            "pour l'année 2026. Interdictions complémentaires: période hivernale "
            "les samedis 7 février 2026. Interdictions particulières.</body></html>"
        ).encode("utf-8")
        fr_client = _StubClient(fr_html, "https://www.bison-fute.gouv.fr/regime-general,10852.html")
        fr_out = collect_fr_dila(fr_client, 2026, "2026-12-26T02:00:00Z", include_next_year_january=True)  # type: ignore[arg-type]
        self.assertEqual(fr_client.calls, 1)
        self.assertEqual(fr_out.status.status, "AVAILABLE")
        self.assertIn("2027-01", fr_out.status.coveredMonths)
        jan_fr = [r for r in fr_out.restrictions if r.dateIso.startswith("2027-01")]
        self.assertTrue(jan_fr)
        self.assertTrue(all("JORFTEXT000053324056" not in r.documentUrl for r in jan_fr))
        self.assertTrue(all(r.category == "LEGAL_BAN" for r in jan_fr))
        self.assertTrue(all(validate_restriction(r, "2026-12-26")[0] for r in fr_out.restrictions))

    def test_it_2026_decree_not_copied_to_2027_and_2027_metadata_clean(self):
        text_2026 = "Calendario divieti 2026\nGENNAIO\n1 giovedì 09:00 22:00"
        self.assertEqual(
            parse_mit_decree_text(text_2026, 2027, "https://www.mit.gov.it/x.pdf", "2027-01-01T02:00:00Z"),
            [],
        )
        text_2027 = "Calendario divieti 2027\nGENNAIO\n1 venerdì 09:00 22:00"
        recs_2027 = parse_mit_decree_text(text_2027, 2027, "https://www.mit.gov.it/2027.pdf", "2027-01-01T02:00:00Z")
        self.assertEqual(len(recs_2027), 1)
        self.assertNotIn("325", recs_2027[0].actIdentifier)
        self.assertNotIn("325", recs_2027[0].baseActId)
        self.assertTrue(validate_restriction(recs_2027[0], "2027-01-01")[0])

    def test_fr_2027_no_2026_doc_url(self):
        recs = build_fr_records({"verbatim": "Arrêté du 16 avril 2021"}, [], [], 2027, "2027-01-01T02:00:00Z")
        self.assertTrue(recs)
        self.assertTrue(all("JORFTEXT000053324056" not in r.documentUrl for r in recs))
        self.assertTrue(all(r.validFromIso == "2027-01-01" for r in recs))

    def test_nl_be_datex_extracts_from_value_skips_rerouting_and_fails_closed_without_motorway(self):
        nl_xml = b"""<mc:messageContainer xmlns:sit="http://datex2.eu/schema/3/situation" xmlns:mc="http://datex2.eu/schema/3/messageContainer" xmlns:com="http://datex2.eu/schema/3/common" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><mc:payload>
        <com:publicationTime>2027-01-01T02:00:00Z</com:publicationTime>
        <sit:situationRecord xsi:type="sit:RoadOrCarriagewayOrLaneManagement" id="NL_TEXT_OK">
          <sit:validity><com:validityStatus>definedByValidityTimeSpec</com:validityStatus>
          <com:validityTimeSpecification><com:overallStartTime>2027-01-02T10:00:00Z</com:overallStartTime><com:overallEndTime>2027-01-03T10:00:00Z</com:overallEndTime></com:validityTimeSpecification></sit:validity>
          <sit:generalPublicComment><sit:comment><com:values><com:value lang="nl">Op de A17 volledige afsluiting richting Roosendaal</com:value></com:values></sit:comment></sit:generalPublicComment>
          <sit:roadOrCarriagewayOrLaneManagementType>roadClosed</sit:roadOrCarriagewayOrLaneManagementType>
        </sit:situationRecord>
        <sit:situationRecord xsi:type="sit:RoadOrCarriagewayOrLaneManagement" id="NL_REROUTE_ONLY">
          <sit:validity><com:validityStatus>definedByValidityTimeSpec</com:validityStatus>
          <com:validityTimeSpecification><com:overallStartTime>2027-01-02T10:00:00Z</com:overallStartTime><com:overallEndTime>2027-01-03T10:00:00Z</com:overallEndTime></com:validityTimeSpecification></sit:validity>
          <sit:reroutingManagement><sit:reroutingItineraryDescription><com:values><com:value lang="nl">Omleiding via A12</com:value></com:values></sit:reroutingItineraryDescription></sit:reroutingManagement>
          <sit:roadOrCarriagewayOrLaneManagementType>roadClosed</sit:roadOrCarriagewayOrLaneManagementType>
        </sit:situationRecord>
        <sit:situationRecord xsi:type="sit:RoadOrCarriagewayOrLaneManagement" id="NL_NO_ROAD">
          <sit:validity><com:validityStatus>definedByValidityTimeSpec</com:validityStatus>
          <com:validityTimeSpecification><com:overallStartTime>2027-01-02T10:00:00Z</com:overallStartTime><com:overallEndTime>2027-01-03T10:00:00Z</com:overallEndTime></com:validityTimeSpecification></sit:validity>
          <sit:roadOrCarriagewayOrLaneManagementType>roadClosed</sit:roadOrCarriagewayOrLaneManagementType>
        </sit:situationRecord>
        </mc:payload></mc:messageContainer>"""
        nl_recs, nl_rej = parse_datex_full_closures(
            nl_xml,
            country="NL",
            source_id="nl_ndw_afsluitingen",
            tz_name="Europe/Amsterdam",
            road_regex=_NL_ROAD_RE,
            doc_url="https://opendata.ndw.nu/",
            license_name="CC0",
            license_url="https://docs.ndw.nu/",
            attribution="NDW",
            region_label="Olanda",
            limitation="test",
            now_iso="2027-01-01T02:00:00Z",
        )
        self.assertEqual([r.roadNumber for r in nl_recs], ["A17"])
        self.assertEqual(nl_rej, 2)
        self.assertTrue(validate_restriction(nl_recs[0], "2027-01-01")[0])

        be_xml = b"""<payload xmlns="http://datex2.eu/schema/3/common" xmlns:ns2="http://datex2.eu/schema/3/situation" xmlns:ns3="http://datex2.eu/schema/3/locationReferencing" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
        <publicationTime>2027-01-01T02:00:00Z</publicationTime>
        <ns2:situationRecord xsi:type="ns2:RoadOrCarriagewayOrLaneManagement" id="BE_ALERTC_ONLY">
          <ns2:validity><validityStatus>active</validityStatus><validityTimeSpecification><overallStartTime>2027-01-02T10:00:00Z</overallStartTime><overallEndTime>2027-01-03T10:00:00Z</overallEndTime></validityTimeSpecification></ns2:validity>
          <ns3:alertCLocationTableNumber>601</ns3:alertCLocationTableNumber><ns3:specificLocation>14110</ns3:specificLocation>
          <ns2:roadOrCarriagewayOrLaneManagementType>roadClosed</ns2:roadOrCarriagewayOrLaneManagementType>
        </ns2:situationRecord>
        <ns2:situationRecord xsi:type="ns2:RoadOrCarriagewayOrLaneManagement" id="BE_TEXT_OK">
          <ns2:validity><validityStatus>active</validityStatus><validityTimeSpecification><overallStartTime>2027-01-02T10:00:00Z</overallStartTime><overallEndTime>2027-01-03T10:00:00Z</overallEndTime></validityTimeSpecification></ns2:validity>
          <ns2:generalPublicComment><ns2:comment><values><value lang="nl">Volledige afsluiting E19 richting Antwerpen</value></values></ns2:comment></ns2:generalPublicComment>
          <ns2:roadOrCarriagewayOrLaneManagementType>roadClosed</ns2:roadOrCarriagewayOrLaneManagementType>
        </ns2:situationRecord>
        </payload>"""
        be_recs, be_rej = parse_datex_full_closures(
            be_xml,
            country="BE",
            source_id="be_vlaanderen_datex2",
            tz_name="Europe/Brussels",
            road_regex=_BE_ROAD_RE,
            doc_url="https://www.verkeerscentrum.be/",
            license_name="Vlaanderen",
            license_url="https://www.verkeerscentrum.be/",
            attribution="BE",
            region_label="Flandra",
            limitation="test",
            now_iso="2027-01-01T02:00:00Z",
        )
        self.assertEqual([r.roadNumber for r in be_recs], ["E19"])
        self.assertEqual(be_rej, 1)
        self.assertTrue(validate_restriction(be_recs[0], "2027-01-01")[0])


if __name__ == "__main__":
    unittest.main()
