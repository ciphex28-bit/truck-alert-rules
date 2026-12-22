import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.collectors.es_boe_collector import collect_es_boe
from pipeline.collectors.es_catalonia import COLUMNS
from pipeline.schema import validate_restriction


def row(*cells):
    return "<tr>" + "".join(f"<td>{value}</td>" for value in cells) + "</tr>"


def calendar(label, codes):
    return row(label, *(codes.get(i, "") for i in range(len(COLUMNS))))


class CataloniaTests(unittest.TestCase):
    def collect(self, matrix, change=True):
        roads = "".join(
            row(road, i, "from", i + 1, "to", "BCN")
            for i, road in enumerate(["AP-7", "A-2", "A-2", "C-32", "C-32", "N-145", "N-II", "C-35", "C-14"])
        )
        base = (
            "ISP/300/2026 BOE-A-2026-16758<h5>ANEXO A</h5><table>"
            + row("Roads")
            + roads
            + "</table><table>"
            + row("Networks")
            + row("Vía", *COLUMNS)
            + matrix
            + "</table><h5>ANEXO B</h5>"
        )
        amendment = (
            "ISP/1933/2026 M de 10 a 14 horas, T de 17 a 22 horas y D de 10 a 22 horas "
            "**** Restricciones D, para conjuntos euromodulares"
        )

        def fetch(url, max_bytes):
            self.assertTrue(url.startswith("https://www.boe.es/buscar/doc.php?id="))
            doc = {"6095": base, "16758": amendment if change else ""}.get(url.split("-")[-1], "")
            return SimpleNamespace(body=doc.encode())

        # This fixture only supplies SCT documents, not the independent Navarra annex.
        with patch(
            "pipeline.collectors.es_boe_collector.TERRITORY_ACTS_2026",
            (("BOE-A-2026-6095", "Catalonia (SCT)", "catalonia", True),),
        ):
            return collect_es_boe(SimpleNamespace(get_bytes=fetch), 2026, "2026-12-22T00:00:00Z")

    def test_cells_and_direction(self):
        result = self.collect(calendar("Martes 8/12.", {1: "T (B)", 5: "M", 7: "D"}))
        self.assertIsNone(result.status.error)
        self.assertEqual(
            [(r.roadNumber, r.kmStart, r.direction, r.timeStart) for r in result.restrictions],
            [
                ("A-2", "1", "Barcelona", "17:00"),
                ("C-32", "3", "Ambos sentidos", "10:00"),
                ("C-32", "4", "Ambos sentidos", "10:00"),
                ("A-2", "2", "Ambos sentidos", "10:00"),
            ],
        )
        for r in result.restrictions:
            self.assertTrue(validate_restriction(r, "2026-12-22")[0])
            self.assertEqual((r.thresholdKg, r.thresholdOperator), (7500, "STRICTLY_GREATER"))
            self.assertEqual(r.modificationActId, "BOE-A-2026-16758")

    def test_recurring_and_holidays(self):
        result = self.collect(
            calendar("Sábados del 28/11 al 26/12.", {17: "M", 18: "M"})
            + calendar("Domingos y festivos del 6/12 al 27/12.", {17: "T", 18: "T"})
            + calendar("Domingos.", {12: "T"})
            + calendar("Domingo 5/04.", {12: "T"})
            + calendar("Domingos y festivos del 21/06 al 13/09.", {13: "T ****"})
        )
        self.assertIsNone(result.status.error)
        records = result.restrictions
        self.assertEqual(
            [r.timeStart for r in records if r.roadNumber == "C-14" and r.dateIso == "2026-12-26"],
            ["10:00", "17:00"],
        )
        self.assertEqual(sum(r.dateIso == "2026-12-25" for r in records), 2)
        self.assertEqual(sum(r.dateIso == "2026-04-05" for r in records), 1)
        self.assertFalse(any(r.dateIso < "2026-02-19" or r.roadNumber == "C-35" for r in records))

    def test_footnotes_and_unverified_documents(self):
        result = self.collect(
            calendar("Domingo 17/05.", {0: "***", 20: "6 a 20 h"})
            + calendar("Lunes 25/05.", {0: "T (B)**"})
            + calendar("Miércoles 12/08*****.", {0: "T"})
        )
        self.assertEqual(
            [(r.kmStart, r.kmEnd, r.timeStart, r.timeEnd) for r in result.restrictions],
            [
                ("84", "149", "09:00", "17:00"),
                ("28", "32", "06:00", "20:00"),
                ("84,5", "210", "17:00", "22:00"),
                ("265", "344", "17:00", "22:00"),
            ],
        )
        for invalid in (
            self.collect(calendar("Martes 8/12.", {0: "T"}), change=False),
            self.collect(row("Martes 8/12.", "T")),
            self.collect(calendar("Martes 8/12.", {0: "X"})),
        ):
            self.assertTrue(invalid.status.error)
            self.assertEqual(invalid.restrictions, [])
