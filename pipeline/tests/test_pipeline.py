"""Comprehensive unit tests for TruckAlert weekly official rules pipeline."""

from __future__ import annotations

from datetime import date
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import zipfile

from pipeline.build_bundle import (
    load_previous_bundle,
    merge_collector_outputs,
    write_bundle_artifacts,
)
from pipeline.collectors import CollectorOutput
from pipeline.collectors.cz_si_collector import (
    build_cz_records,
    build_si_records,
    verify_cz_section43_text,
    verify_si_odre2090_text,
)
from pipeline.collectors.de_xml_collector import (
    build_de_ferienreise_records,
    build_de_stvo_records,
    parse_ferienreise_xml,
    parse_stvo_xml,
)
from pipeline.collectors.es_boe_collector import BOE_ATTRIBUTION, _extract_boe_html_lines, parse_boe_document_text
from pipeline.collectors.fr_dila_collector import (
    ATTRIBUTION_FR,
    build_fr_records,
    extract_matching_xml_from_tar_gz,
    parse_dila_arrete_xml,
    parse_french_seasonal_dates,
)
from pipeline.collectors.it_mit_collector import ATTRIBUTION_IT, parse_mit_decree_text
from pipeline.collectors.nl_be_datex_collector import (
    BE_ATTRIBUTION,
    BE_DOCS_URL,
    BE_LICENSE_NAME,
    BE_LICENSE_URL,
    NL_ATTRIBUTION,
    NL_DOCS_URL,
    NL_LICENSE_NAME,
    NL_LICENSE_URL,
    _BE_ROAD_RE,
    _NL_ROAD_RE,
    parse_datex_full_closures,
)
from pipeline.holidays import easter_sunday, german_stvo30_holidays, german_summer_saturdays
from pipeline.http_security import (
    decompress_gzip_bounded,
    extract_primary_xml_from_zip,
    parse_xml_safe,
    reject_doctype_xxe,
)
from pipeline.schema import (
    SCHEMA_VERSION,
    SUPPORTED_COUNTRIES_8,
    TARGET_MIN_INCLUSIVE_KG,
    BundleDocument,
    BundleRestriction,
    BundleSourceStatus,
    is_mass_in_target_audience,
    is_official_https_url,
    validate_bundle_dict,
    validate_restriction,
)

NOW_ISO = "2026-06-15T02:00:00Z"
TODAY_ISO = "2026-06-15"


def _sample_restriction(**overrides: object) -> BundleRestriction:
    base: dict[str, object] = {
        "id": "de_stvo30_2026-06-21",
        "sourceId": "de_stvo_30",
        "country": "DE",
        "region": "Germania (Național)",
        "roadNumber": "Rețea Germania",
        "kmStart": "-",
        "kmEnd": "-",
        "direction": "Ambele sensuri",
        "dateIso": "2026-06-21",
        "endDateIso": "2026-06-21",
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
        "reason": "Duminică — Sonntagsfahrverbot (StVO § 30)",
        "summaryRo": "Interdicție legală Germania 00:00–22:00.",
        "originalTextVerbatim": "An Sonntagen und Feiertagen in der Zeit von 0 bis 22 Uhr...",
        "exemptions": "Derogări StVO § 30 Abs. 3.",
        "trailerConditions": "> 7.5 t și camioane cu remorcă.",
        "appliesToNetwork": True,
        "applicableRegions": ["Toate landurile (DE)"],
        "isAutonomousZone": False,
        "actIdentifier": "StVO 2013 § 30",
        "baseActId": "StVO 2013",
        "modificationActId": "",
        "legalReference": "StVO § 30 Abs. 3 & 4",
        "licenseName": "§ 5 Abs. 1 UrhG",
        "licenseUrl": "https://www.gesetze-im-internet.de/urhg/__5.html",
        "attribution": "BMJ — gesetze-im-internet.de",
        "documentUrl": "https://www.gesetze-im-internet.de/stvo_2013/__30.html",
        "documentLocation": "§ 30",
        "documentVersion": "2026",
        "publishedAtIso": "2013-03-06",
        "modifiedAtIso": "2026-01-01",
        "lastVerifiedAtIso": NOW_ISO,
        "validFromIso": "2026-01-01",
        "validUntilIso": "2026-12-31",
        "recurrenceRule": "Duminici 00:00-22:00",
        "sourceLanguage": "de",
        "coverageLimitation": "",
    }
    base.update(overrides)
    return BundleRestriction(**base)  # type: ignore[arg-type]


class SchemaAndSecurityTests(unittest.TestCase):
    def test_exact_8_countries_and_inclusive_7500_kg(self) -> None:
        self.assertEqual(SUPPORTED_COUNTRIES_8, ("DE", "FR", "CZ", "ES", "IT", "NL", "BE", "SI"))
        self.assertNotIn("SK", SUPPORTED_COUNTRIES_8)
        self.assertNotIn("HU", SUPPORTED_COUNTRIES_8)

        self.assertFalse(is_mass_in_target_audience(3500))
        self.assertFalse(is_mass_in_target_audience(7499))
        self.assertTrue(is_mass_in_target_audience(7500))
        self.assertTrue(is_mass_in_target_audience(12000))
        self.assertFalse(is_mass_in_target_audience(True))  # type: ignore[arg-type]
        self.assertFalse(is_mass_in_target_audience(False))  # type: ignore[arg-type]

    def test_official_https_url_allowlist_and_lookalikes(self) -> None:
        self.assertTrue(is_official_https_url("https://www.gesetze-im-internet.de/stvo_2013/xml.zip"))
        self.assertTrue(is_official_https_url("https://www.boe.es/datosabiertos/api/legislacion-consolidada/id/BOE-A-2026-1255"))
        self.assertTrue(is_official_https_url("https://e-sbirka.gov.cz/sb/2000/361"))
        # Prohibited private Czech site & lookalike hosts & HTTP
        self.assertFalse(is_official_https_url("https://www.zakonyprolidi.cz/cs/2000-361"))
        self.assertFalse(is_official_https_url("http://www.boe.es/buscar/doc.php?id=BOE-A-2026-1255"))
        self.assertFalse(is_official_https_url("https://www.boe.es.evil.example/doc"))
        self.assertFalse(is_official_https_url("https://user:pass@www.boe.es/doc"))
        self.assertFalse(is_official_https_url("https://www.boe.es:8443/doc"))

    def test_validate_restriction_rejects_bad_records(self) -> None:
        ok, _ = validate_restriction(_sample_restriction(), TODAY_ISO)
        self.assertTrue(ok)

        # Reject non-8 country
        self.assertFalse(validate_restriction(_sample_restriction(country="SK"), TODAY_ISO)[0])
        self.assertFalse(validate_restriction(_sample_restriction(country="HU"), TODAY_ISO)[0])
        # Reject sub-7.5t threshold & bool-as-int
        self.assertFalse(validate_restriction(_sample_restriction(thresholdKg=3500), TODAY_ISO)[0])
        self.assertFalse(validate_restriction(_sample_restriction(thresholdKg=True), TODAY_ISO)[0])
        # Reject PLANNED_OTHER & lane/ramp closure scopes
        self.assertFalse(validate_restriction(_sample_restriction(category="PLANNED_OTHER"), TODAY_ISO)[0])
        self.assertFalse(
            validate_restriction(
                _sample_restriction(category="PLANNED_CLOSURE", closureScope="LANE", thresholdKg=None),
                TODAY_ISO,
            )[0]
        )
        # Reject expired or withdrawn
        self.assertFalse(validate_restriction(_sample_restriction(validUntilIso="2026-01-01"), TODAY_ISO)[0])
        self.assertFalse(validate_restriction(_sample_restriction(dataStatus="WITHDRAWN"), TODAY_ISO)[0])
        # Reject non-allowlisted URL
        self.assertFalse(
            validate_restriction(_sample_restriction(documentUrl="https://zakonyprolidi.cz/cs/2000-361"), TODAY_ISO)[0]
        )

    def test_xml_xxe_zip_and_gzip_guards(self) -> None:
        # XXE after 5000 chars must still be caught
        padded_xxe = b"<!-- " + (b"x" * 6000) + b" --><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><root/>"
        with self.assertRaises(PermissionError):
            reject_doctype_xxe(padded_xxe)
        with self.assertRaises(PermissionError):
            parse_xml_safe(padded_xxe)

        # ZIP traversal blocked
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.xml", "<root/>")
        with self.assertRaises(PermissionError):
            extract_primary_xml_from_zip(buf.getvalue())

        # ZIP excessive entries blocked (> 512)
        buf_many = io.BytesIO()
        with zipfile.ZipFile(buf_many, "w") as zf:
            for idx in range(520):
                zf.writestr(f"f{idx}.txt", "a")
        with self.assertRaises(PermissionError):
            extract_primary_xml_from_zip(buf_many.getvalue())

        # GZIP bomb cap enforced
        gz_payload = gzip.compress(b"A" * 2048)
        self.assertEqual(len(decompress_gzip_bounded(gz_payload, max_uncompressed=4096)), 2048)
        with self.assertRaises(PermissionError):
            decompress_gzip_bounded(gz_payload, max_uncompressed=512)


class HolidayAndCollectorsTests(unittest.TestCase):
    def test_holidays_2026(self) -> None:
        self.assertEqual(easter_sunday(2026), date(2026, 4, 5))
        de_hols = german_stvo30_holidays(2026)
        by_orig = {h.name_original: h for h in de_hols}
        self.assertIn("Karfreitag", by_orig)
        self.assertTrue(by_orig["Karfreitag"].is_national)
        self.assertFalse(by_orig["Fronleichnam"].is_national)
        self.assertEqual(len(german_summer_saturdays(2026)), 9)  # July 4,11,18,25 + Aug 1,8,15,22,29

    def test_de_stvo_and_ferienreise_collectors(self) -> None:
        stvo_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <dokumente>
          <norm>
            <metadaten>
              <ausfertigung-datum>2013-03-06</ausfertigung-datum>
              <standkommentar>Zuletzt geaendert 2025</standkommentar>
              <enbez>\xc2\xa7 30</enbez>
            </metadaten>
            <textdaten><text><Content>
              <P>An Sonntagen und Feiertagen in der Zeit von 0 bis 22 Uhr duerfen zur geschaeftsmaessigen Gueterbefoerderung bestimmte Lastkraftwagen mit einer zulaessigen Gesamtmasse ueber 7,5 t sowie Anhaenger hinter Lastkraftwagen nicht gefuehrt werden. Fronleichnam, Reformationstag, Allerheiligen.</P>
            </Content></text></textdaten>
          </norm>
        </dokumente>"""
        parsed_stvo = parse_stvo_xml(stvo_xml)
        self.assertTrue(parsed_stvo["has_75t"])
        self.assertTrue(parsed_stvo["has_0_22"])
        self.assertTrue(parsed_stvo["has_trailer"])
        self.assertTrue(parsed_stvo["has_regional"])
        recs = build_de_stvo_records(parsed_stvo, 2026, NOW_ISO)
        self.assertGreaterEqual(len(recs), 58)
        self.assertTrue(all(validate_restriction(r, TODAY_ISO)[0] for r in recs))

        fer_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <dokumente>
          <norm>
            <metadaten><enbez>\xc2\xa7 1</enbez></metadaten>
            <textdaten><text><Content>
              <P>An allen Samstagen vom 1. Juli bis einschliesslich 31. August jeweils in der Zeit von 7.00 Uhr bis 20.00 Uhr.</P>
              <table><tgroup><tbody>
                <row><entry>A 1</entry><entry>Koeln-West bis Kreuz Leverkusen</entry></row>
                <row><entry>B 31</entry><entry>Stockach-Ost bis Sigmarszell</entry></row>
              </tbody></tgroup></table>
            </Content></text></textdaten>
          </norm>
        </dokumente>"""
        parsed_fer = parse_ferienreise_xml(fer_xml)
        self.assertTrue(parsed_fer["has_period"])
        self.assertTrue(parsed_fer["has_hours"])
        self.assertIn("A1", parsed_fer["segments"])  # type: ignore[operator]
        self.assertNotIn("B31", parsed_fer["segments"])  # type: ignore[operator]
        fer_recs = build_de_ferienreise_records(parsed_fer, 2026, NOW_ISO)
        self.assertEqual(len(fer_recs), 9)  # 9 summer Saturdays * 1 Autobahn (B31 excluded)
        self.assertTrue(all(validate_restriction(r, TODAY_ISO)[0] for r in fer_recs))

    def test_fr_dila_collector(self) -> None:
        dila_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b"<TEXTE_VERSION><META><META_COMMUN><ID>JORFTEXT000053324056</ID></META_COMMUN></META>"
            b"<BLOC_TEXTUEL><CONTENU>"
            b"Arrete du 16 avril 2021 relatif aux vehicules de plus de 7,5 tonnes a 22 heures. "
            b"Periode hivernale Auvergne-Rhone-Alpes : les samedis 7, 14 fevrier 2026. "
            b"Periode estivale : les samedis 4, 11 juillet 2026 et 1 aout 2026."
            b"</CONTENU></BLOC_TEXTUEL></TEXTE_VERSION>"
        )
        # Test tar.gz extraction with traversal ignored
        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
            info = tarfile.TarInfo(name="jorf/JORFTEXT000053324056.xml")
            info.size = len(dila_xml)
            tf.addfile(info, io.BytesIO(dila_xml))
            bad = tarfile.TarInfo(name="../JORFTEXT000053324056.xml")
            bad.size = 7
            tf.addfile(bad, io.BytesIO(b"<root/>"))
        found = extract_matching_xml_from_tar_gz(tar_buf.getvalue(), ("JORFTEXT000053324056",))
        self.assertEqual(len(found), 1)

        parsed = parse_dila_arrete_xml(found[0][1], 2026)
        self.assertTrue(parsed["has_general_2021"])
        winter, summer = parse_french_seasonal_dates(str(parsed["verbatim"]), 2026)
        self.assertEqual(winter, [date(2026, 2, 7), date(2026, 2, 14)])
        self.assertEqual(summer, [date(2026, 7, 4), date(2026, 7, 11), date(2026, 8, 1)])

        recs = build_fr_records(parsed, winter, summer, 2026, NOW_ISO, "JORFTEXT000053324056")
        self.assertTrue(any(r.id == "fr_dila_summer_2026-07-04" for r in recs))
        self.assertTrue(any(r.id == "fr_dila_winter_aura_2026-02-07" for r in recs))
        self.assertTrue(all(r.attribution == ATTRIBUTION_FR for r in recs))
        self.assertTrue(all(validate_restriction(r, "2026-01-01")[0] for r in recs))

    def test_dgt_shared_dates_and_merged_highway_cells_reject_national_roads(self) -> None:
        table = """
        <table><caption>Jueves 24 y 31 de diciembre</caption><tbody>
        <tr><td rowspan="3">A-1</td><td>64,1</td><td>Benabarre</td>
        <td>116,1</td><td>Santoréns</td><td rowspan="3">17,00-24,00</td>
        <td rowspan="3">Frontera Francia</td></tr>
        <tr><td>119,5</td><td>Buira</td><td>120,9</td><td>Bonansa</td></tr>
        <tr><td>133,6</td><td>Ginaste</td><td>149,2</td><td>Aneto</td></tr>
        </tbody></table>"""
        national_table = table.replace("A-1", "N-230")
        doc = "<h5>ANEXO II</h5>" + table + national_table + "<h5>ANEXO III</h5>" + table.replace("A-1", "N-340")
        lines, _ = _extract_boe_html_lines(doc)
        records = parse_boe_document_text(
            "\n".join(lines), act_id="BOE-A-2026-1255", territory_label="DGT",
            is_autonomous=False, target_year=2026, now_iso=NOW_ISO,
        )
        self.assertEqual(len(records), 6)
        self.assertEqual(len({r.id for r in records}), 6)
        self.assertEqual({(r.dateIso, r.kmStart, r.kmEnd) for r in records}, {
            (day, start, end) for day in ("2026-12-24", "2026-12-31")
            for start, end in (("64,1", "116,1"), ("119,5", "120,9"), ("133,6", "149,2"))
        })
        for r in records:
            self.assertEqual((r.roadNumber, r.timeStart, r.timeEnd, r.direction),
                             ("A-1", "17:00", "24:00", "Frontera Francia"))
            self.assertTrue(validate_restriction(r, TODAY_ISO)[0])
        self.assertFalse(validate_restriction(_sample_restriction(country="ES", roadNumber="N-230", appliesToNetwork=False), TODAY_ISO)[0])
        self.assertFalse(validate_restriction(_sample_restriction(country="DE", roadNumber="B31", appliesToNetwork=False), TODAY_ISO)[0])

    def test_es_boe_collector_and_mandatory_credit(self) -> None:
        boe_text = "\n".join(
            [
                "Restricciones 25 de julio de 2026 en la autopista AP-7 de 08:00 a 22:00 para vehiculos > 7.500 kg.",
                "Restricciones 26 de julio de 2026 en A-1 de 10:00 a 20:00 mercancías peligrosas ADR.",
                "Carretera nacional N-340 de 08:00 a 22:00.",
            ]
        )
        recs = parse_boe_document_text(
            boe_text,
            act_id="BOE-A-2026-1255",
            territory_label="Spania — DGT Național",
            is_autonomous=False,
            target_year=2026,
            now_iso=NOW_ISO,
        )
        self.assertEqual(len(recs), 2)
        self.assertEqual({r.roadNumber for r in recs}, {"AP-7", "A-1"})
        self.assertTrue(any(r.vehicleCategory == "ADR" for r in recs))
        for r in recs:
            self.assertIn("Basado en datos de la Agencia Estatal Boletín Oficial del Estado", r.attribution)
            self.assertEqual(r.attribution, BOE_ATTRIBUTION)
            self.assertTrue(validate_restriction(r, TODAY_ISO)[0])

        # Derogated resolution must emit 0 records
        self.assertEqual(
            parse_boe_document_text(
                boe_text,
                act_id="BOE-A-2026-1255",
                territory_label="Spania — DGT Național",
                is_autonomous=False,
                target_year=2026,
                now_iso=NOW_ISO,
                is_derogated=True,
            ),
            [],
        )

    def test_it_mit_collector_refuses_wrong_year(self) -> None:
        mit_text = "\n".join(
            [
                "Allegat o A AN NO 202 6",
                "GE NNAIO",
                "1 giov edì 09:00 22:00",
                "5 lunedì 16 :00 22:00",
                "luglio 4 sabato 08:00 - 16:00",
                "5 luglio domenica 07:00 - 22:00",
            ]
        )
        doc_url = "https://www.mit.gov.it/nfsmitgov/files/media/normativa/2026-01/DM_325.pdf"
        recs_2026 = parse_mit_decree_text(mit_text, 2026, doc_url, NOW_ISO)
        self.assertEqual(len(recs_2026), 4)
        self.assertEqual(recs_2026[0].attribution, ATTRIBUTION_IT)
        self.assertTrue(all(validate_restriction(r, TODAY_ISO)[0] for r in recs_2026))
        # Must NEVER copy 2026 decree into 2027
        self.assertEqual(parse_mit_decree_text(mit_text, 2027, doc_url, NOW_ISO), [])

    def test_nl_and_be_datex_strict_full_closures_only(self) -> None:
        datex_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <payload xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
          <publicationTime>2026-06-15T02:00:00Z</publicationTime>
          <situationRecord id="ok_full" xsi:type="RoadOrCarriagewayOrLaneManagement">
            <validityStatus>active</validityStatus>
            <overallStartTime>2026-06-20T20:00:00Z</overallStartTime>
            <overallEndTime>2026-06-21T06:00:00Z</overallEndTime>
            <roadNumber>A12</roadNumber>
            <roadOrCarriagewayOrLaneManagementType>roadClosed</roadOrCarriagewayOrLaneManagementType>
            <value>Volledige afsluiting A12</value>
          </situationRecord>
          <situationRecord id="bad_lane" xsi:type="RoadOrCarriagewayOrLaneManagement">
            <validityStatus>active</validityStatus>
            <overallStartTime>2026-06-20T20:00:00Z</overallStartTime>
            <overallEndTime>2026-06-21T06:00:00Z</overallEndTime>
            <roadNumber>A2</roadNumber>
            <roadOrCarriagewayOrLaneManagementType>laneClosed</roadOrCarriagewayOrLaneManagementType>
          </situationRecord>
          <situationRecord id="bad_works" xsi:type="MaintenanceWorks">
            <validityStatus>active</validityStatus>
            <overallStartTime>2026-06-20T20:00:00Z</overallStartTime>
            <overallEndTime>2026-06-21T06:00:00Z</overallEndTime>
            <roadNumber>A4</roadNumber>
            <roadOrCarriagewayOrLaneManagementType>roadClosed</roadOrCarriagewayOrLaneManagementType>
          </situationRecord>
          <situationRecord id="bad_acc" xsi:type="Accident">
            <validityStatus>active</validityStatus>
            <overallStartTime>2026-06-20T20:00:00Z</overallStartTime>
            <overallEndTime>2026-06-21T06:00:00Z</overallEndTime>
            <roadNumber>E40</roadNumber>
            <roadOrCarriagewayOrLaneManagementType>carriagewayClosed</roadOrCarriagewayOrLaneManagementType>
          </situationRecord>
        </payload>"""

        nl_recs, nl_rej = parse_datex_full_closures(
            datex_xml,
            country="NL",
            source_id="nl_ndw_afsluitingen",
            tz_name="Europe/Amsterdam",
            road_regex=_NL_ROAD_RE,
            doc_url=NL_DOCS_URL,
            license_name=NL_LICENSE_NAME,
            license_url=NL_LICENSE_URL,
            attribution=NL_ATTRIBUTION,
            region_label="Olanda (NDW)",
            limitation="Instantaneu de luni.",
            now_iso=NOW_ISO,
        )
        self.assertEqual(len(nl_recs), 1)
        self.assertEqual(nl_recs[0].roadNumber, "A12")
        self.assertEqual(nl_recs[0].closureScope, "FULL_ROAD")
        self.assertEqual(nl_rej, 3)
        self.assertTrue(validate_restriction(nl_recs[0], TODAY_ISO)[0])

        be_xml = datex_xml.replace(b"A12", b"E19").replace(b"roadClosed", b"carriagewayClosed")
        be_recs, _ = parse_datex_full_closures(
            be_xml,
            country="BE",
            source_id="be_vlaanderen_datex2",
            tz_name="Europe/Brussels",
            road_regex=_BE_ROAD_RE,
            doc_url=BE_DOCS_URL,
            license_name=BE_LICENSE_NAME,
            license_url=BE_LICENSE_URL,
            attribution=BE_ATTRIBUTION,
            region_label="Belgia — Flandra",
            limitation="Doar Flandra.",
            now_iso=NOW_ISO,
        )
        self.assertEqual(len(be_recs), 1)
        self.assertEqual(be_recs[0].roadNumber, "E19")
        self.assertEqual(be_recs[0].closureScope, "CARRIAGEWAY")
        self.assertTrue(be_recs[0].isAutonomousZone)

    def test_cz_and_si_verifiers_and_builders(self) -> None:
        cz_text = "Zákon 361/2000 § 43: vozidla nad 7 500 kg v neděli od 13.00 do 22.00 hodin."
        self.assertTrue(verify_cz_section43_text(cz_text))
        self.assertFalse(verify_cz_section43_text("<html><body>Loading SPA...</body></html>"))
        cz_recs = build_cz_records(2026, cz_text, NOW_ISO)
        self.assertTrue(any(r.timeStart == "17:00" and r.timeEnd == "21:00" for r in cz_recs))
        self.assertTrue(any(r.timeStart == "07:00" and r.timeEnd == "13:00" for r in cz_recs))
        self.assertTrue(all(validate_restriction(r, TODAY_ISO)[0] for r in cz_recs))

        si_text = "Odredba ODRE2090: tovorna vozila nad 7,5 t ob nedeljah in praznikih od 8.00 do 22.00."
        self.assertTrue(verify_si_odre2090_text(si_text))
        self.assertFalse(verify_si_odre2090_text("<html>empty</html>"))
        si_recs = build_si_records(2026, si_text, NOW_ISO)
        self.assertGreaterEqual(len(si_recs), 55)
        self.assertTrue(all(validate_restriction(r, TODAY_ISO)[0] for r in si_recs))


class BundleMergeAndArtifactTests(unittest.TestCase):
    def test_fail_closed_merge_and_artifact_sha256(self) -> None:
        prior_valid = _sample_restriction(id="it_mit_2026-07-05", sourceId="it_mit_decree", country="IT", dateIso="2026-07-05", endDateIso="2026-07-05", validUntilIso="2026-12-31", documentUrl="https://www.mit.gov.it/node/21666")
        prior_expired = _sample_restriction(id="it_mit_2025-12-25", sourceId="it_mit_decree", country="IT", dateIso="2025-12-25", endDateIso="2025-12-25", validUntilIso="2025-12-31", documentUrl="https://www.mit.gov.it/node/21666")

        prev_sources = {
            "it_mit_decree": BundleSourceStatus(
                sourceId="it_mit_decree",
                country="IT",
                displayName="IT MIT",
                status="AVAILABLE",
                recordCount=2,
                lastCheckedAtIso="2026-06-08T02:00:00Z",
                lastSuccessAtIso="2026-06-08T02:00:00Z",
                documentUrl="https://www.mit.gov.it/node/21666",
                licenseName="CC BY 3.0 Italia",
                attribution=ATTRIBUTION_IT,
                coveredPeriod="IT MIT (2026)",
                coveredMonths=["2026-07"],
            )
        }
        prev_recs = {"it_mit_decree": [prior_valid, prior_expired]}

        outputs = [
            CollectorOutput(
                status=BundleSourceStatus(
                    sourceId="de_stvo_30",
                    country="DE",
                    displayName="DE StVO",
                    status="AVAILABLE",
                    recordCount=1,
                    lastCheckedAtIso=NOW_ISO,
                    lastSuccessAtIso=NOW_ISO,
                    documentUrl="https://www.gesetze-im-internet.de/stvo_2013/__30.html",
                    licenseName="UrhG",
                    attribution="BMJ",
                    coveredPeriod="DE 2026",
                    coveredMonths=["2026-06"],
                ),
                restrictions=[_sample_restriction()],
            ),
            CollectorOutput(
                status=BundleSourceStatus(
                    sourceId="it_mit_decree",
                    country="IT",
                    displayName="IT MIT",
                    status="UNAVAILABLE",
                    recordCount=0,
                    lastCheckedAtIso=NOW_ISO,
                    lastSuccessAtIso="",
                    documentUrl="https://www.mit.gov.it/node/21666",
                    licenseName="CC BY 3.0 Italia",
                    attribution=ATTRIBUTION_IT,
                    coveredPeriod="",
                    error="HTTP 503",
                ),
                restrictions=[],
            ),
        ]

        sources, recs = merge_collector_outputs(outputs, prev_sources, prev_recs, TODAY_ISO, NOW_ISO)
        status_map = {s.sourceId: s for s in sources}
        self.assertEqual(status_map["de_stvo_30"].status, "AVAILABLE")
        self.assertEqual(status_map["it_mit_decree"].status, "STALE")
        self.assertEqual(status_map["it_mit_decree"].recordCount, 1)  # expired prior purged!
        self.assertEqual(status_map["it_mit_decree"].error, "HTTP 503")
        self.assertEqual(len(recs), 2)

        doc = BundleDocument(
            schemaVersion=SCHEMA_VERSION,
            bundleId="truckalert-eu8-2026-06-15",
            weekKey="2026-06-15",
            generatedAtIso=NOW_ISO,
            supportedCountries=list(SUPPORTED_COUNTRIES_8),
            targetMinMassKg=TARGET_MIN_INCLUSIVE_KG,
            sources=sources,
            restrictions=recs,
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            manifest = write_bundle_artifacts(doc, out_dir)
            bundle_bytes = (out_dir / "rules-bundle.json").read_bytes()
            sha_text = (out_dir / "rules-bundle.json.sha256").read_text(encoding="ascii").strip()
            expected_sha = hashlib.sha256(bundle_bytes).hexdigest()
            self.assertTrue(sha_text.startswith(expected_sha))
            self.assertEqual(manifest["sha256"], expected_sha)
            self.assertEqual(manifest["totalRestrictions"], 2)

            ok, reason = validate_bundle_dict(json.loads(bundle_bytes.decode("utf-8")))
            self.assertTrue(ok, reason)

            loaded_src, loaded_recs = load_previous_bundle(out_dir / "rules-bundle.json")
            self.assertIn("de_stvo_30", loaded_src)
            self.assertEqual(len(loaded_recs["it_mit_decree"]), 1)

            # Verify per-country JSON artifacts, exact file SHA-256, and timestamp-invariant contentHash
            self.assertEqual(set(manifest["countries"].keys()), set(SUPPORTED_COUNTRIES_8))
            for code, meta in manifest["countries"].items():
                c_bytes = (out_dir / meta["path"]).read_bytes()
                self.assertEqual(hashlib.sha256(c_bytes).hexdigest(), meta["sha256"])
                self.assertEqual(meta["sizeBytes"], len(c_bytes))
            self.assertEqual(manifest["countries"]["DE"]["recordCount"], 1)
            self.assertEqual(manifest["countries"]["IT"]["recordCount"], 1)

            doc_next_day = BundleDocument(
                schemaVersion=SCHEMA_VERSION,
                bundleId="truckalert-eu8-2026-06-16",
                weekKey="2026-06-16",
                generatedAtIso="2026-06-16T02:00:00Z",
                supportedCountries=list(SUPPORTED_COUNTRIES_8),
                targetMinMassKg=TARGET_MIN_INCLUSIVE_KG,
                sources=sources,
                restrictions=[
                    BundleRestriction.from_dict({**r.to_dict(), "lastVerifiedAtIso": "2026-06-16T02:00:00Z"})
                    for r in recs
                ],
            )
            manifest_next = write_bundle_artifacts(doc_next_day, out_dir / "next")
            self.assertEqual(
                manifest["countries"]["DE"]["contentHash"],
                manifest_next["countries"]["DE"]["contentHash"],
            )


if __name__ == "__main__":
    unittest.main()
