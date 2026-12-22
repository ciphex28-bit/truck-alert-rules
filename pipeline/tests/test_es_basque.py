import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.build_bundle import merge_collector_outputs
from pipeline.collectors.es_boe_collector import collect_es_boe
from pipeline.schema import validate_restriction

ACT = "BOE-A-2026-2625"
ROAD = "A-8 | Cantábrico | 119,5. | 139,21. Cantabria. | Cantabria."
ANNEX = f"""ANEXO I
24 de diciembre
ANEXO II
Mercancías general y mercancías peligrosas
Vehículos de más de 7.500 Kg. de MMA
1.º Periodo estival
Restricciones entre el 6 de junio al 6 de septiembre de 2026:
a) Los sábados, domingos y festivos desde las 11:00 horas hasta las 14:00 horas
Vía | Denominación | Inicio | Fin | Sentido
A-8 | Cantábrico | 119,5. | 139,21. Cantabria. | Cantabria.
b) Los domingos y festivos en horario vespertino
Vía | Denominación | Inicio | Fin | Sentido | Horario
A-1 | Madrid-Irun | 321. Burgos. | 329. Treviño. | Vitoria-Gasteiz. | 16:00-21:00
A-1 | Madrid-Irun | 336. Treviño. | 352. Enlace N-622. | Vitoria-Gasteiz. | 16:00-21:00
2.º Fechas específicas
Mercancías
1. Desde las 17:00 hasta las 21:00 horas los siguientes días: 4 de diciembre.
Desde las 11:00 hasta las 14:00 horas los siguientes días: 19, de marzo, 5 de diciembre, y 2 de enero de 2027.
BI-734 | Antigua N-634 | 128,120. | 136,140. | Cantabria.
2. Desde las 16:00 hasta 21:00 horas los siguientes días: 6 y 8 de diciembre, 6 de enero de 2027.
N-634 | Santander | 120,690. | 107. | Bilbao.
3. Desde 10:00 hasta 15:00 horas los siguientes días: 15 de agosto.
{ROAD}
4. Desde 17:00 hasta 21:00 horas los siguientes días: 31 de julio.
{ROAD}
5. Desde las 16:00 hasta las 21:00 horas los siguientes días: 6 de abril.
{ROAD}
6. Desde las 22:00 horas de la víspera hasta las 22:00 horas de los siguientes días: 6 de abril.
Esta restricción sólo afecta al transporte transfronterizo.
AP-8 | Cantábrico | 100. | 0. | Behobia.
ANEXO III"""


class BasqueTests(unittest.TestCase):
    def collect(self, annex=ANNEX, year=2026):
        def fetch(url, max_bytes):
            self.assertEqual(url, "https://www.boe.es/buscar/doc.php?id=" + ACT)
            html = "<dd>32, de 5 de febrero de 2026, páginas 1 a 2</dd>"
            return SimpleNamespace(
                body=(html + "".join(f"<p>{line}</p>" for line in annex.splitlines())).encode()
            )

        with patch(
            "pipeline.collectors.es_boe_collector.TERRITORY_ACTS_2026",
            ((ACT, "Trafikoa", "pais_vasco", True),),
        ):
            return collect_es_boe(SimpleNamespace(get_bytes=fetch), year, f"{year}-01-04T00:00:00Z")

    def test_summer_calendar_directions_and_exclusions(self):
        result = self.collect()
        self.assertIsNone(result.status.error)
        rows = result.restrictions

        def windows(day):
            return sorted((r.roadNumber, r.kmStart, r.timeStart, r.timeEnd) for r in rows if r.dateIso == day)

        self.assertEqual(windows("2026-06-06"), [("A-8", "119,5", "11:00", "14:00")])
        self.assertEqual(len(windows("2026-06-07")), 3)
        self.assertEqual(len(windows("2026-07-25")), 3)
        self.assertEqual(
            windows("2026-08-15"),
            [
                ("A-1", "321", "16:00", "21:00"),
                ("A-1", "336", "16:00", "21:00"),
                ("A-8", "119,5", "10:00", "15:00"),
            ],
        )
        self.assertEqual(len(windows("2026-09-06")), 3)
        self.assertFalse(windows("2026-09-07"))
        self.assertFalse(windows("2026-12-24"))
        for r in rows:
            self.assertTrue(validate_restriction(r, "2026-12-22")[0])
            self.assertNotIn(r.roadNumber, ("AP-8", "N-622"))
            self.assertEqual(
                (r.vehicleCategory, r.thresholdOperator, r.thresholdKg),
                ("OVER_7_5_T", "STRICTLY_GREATER", 7500),
            )

    def test_shared_dates_and_explicit_year_only(self):
        result = self.collect()
        self.assertEqual(
            {r.dateIso for r in result.restrictions if r.roadNumber == "N-634"},
            {"2026-12-06", "2026-12-08", "2027-01-06"},
        )
        self.assertEqual(
            {r.dateIso for r in result.restrictions if r.roadNumber == "BI-734"},
            {"2026-03-19", "2026-12-04", "2026-12-05", "2027-01-02"},
        )
        statuses, records = merge_collector_outputs(
            [self.collect(year=2027)],
            {"boe": result.status},
            {"boe": result.restrictions},
            "2027-01-04",
            "2027-01-04T00:00:00Z",
        )
        self.assertEqual([r.dateIso for r in records], ["2027-01-06"])
        self.assertEqual(statuses[0].status, "STALE")

    def test_unrecognized_layout_is_not_published(self):
        for text in (
            ANNEX.replace("7.500", "3.500"),
            ANNEX.replace("6 y 8", "6 hasta 8"),
            ANNEX.replace("transfronterizo", "general"),
            ANNEX.replace("119,5.", "?"),
        ):
            result = self.collect(text)
            self.assertEqual(result.status.status, "UNAVAILABLE")
            self.assertFalse(result.restrictions)
