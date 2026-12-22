import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.collectors.es_boe_collector import collect_es_boe
from pipeline.schema import validate_restriction

WINDOW = "– Desde las 05:00 hasta las 20:00 horas del sábado 7 de marzo."
WHOLE = "● La carretera NA-5411, en su totalidad, en ambos sentidos."


class NavarraTests(unittest.TestCase):
    def collect(self, *lines, scope="más de 7.500 kg de MMA o MMC"):
        body = "".join(f"<p>{line}</p>" for line in lines)
        doc = f"""
        <dd>27, de 30 de enero de 2026, páginas 1 a 2</dd>
        <h5>ANEXO I</h5><p>24 de diciembre</p>
        <h5>ANEXO II</h5><h5>Mercancías en general</h5><p>{scope} en Navarra:</p>
        <p>Evento:</p>{body}<h5>ANEXO III</h5><p>{WINDOW}</p><p>{WHOLE}</p>"""

        def fetch(url, max_bytes):
            self.assertEqual(url, "https://www.boe.es/buscar/doc.php?id=BOE-A-2026-2147")
            return SimpleNamespace(body=doc.encode())

        with patch(
            "pipeline.collectors.es_boe_collector.TERRITORY_ACTS_2026",
            (("BOE-A-2026-2147", "Navarra", "navarra", True),),
        ):
            return collect_es_boe(SimpleNamespace(get_bytes=fetch), 2026, "2026-12-22T00:00:00Z")

    def test_multiple_roads_and_crossroad(self):
        result = self.collect(
            WINDOW,
            "● La carretera NA-132, entre el P.k. 36 (Tafalla) y el P.k. 47.660 (intersección con NA-5310), en ambos sentidos.",
            WHOLE,
        )
        self.assertIsNone(result.status.error)
        self.assertEqual(
            [(r.roadNumber, r.kmStart, r.kmEnd) for r in result.restrictions],
            [("NA-132", "36", "47.660"), ("NA-5411", "-", "-")],
        )
        for r in result.restrictions:
            self.assertTrue(validate_restriction(r, "2026-12-22")[0])
            self.assertEqual((r.dateIso, r.publishedAtIso), ("2026-03-07", "2026-01-30"))
            self.assertEqual((r.thresholdKg, r.thresholdOperator), (7500, "STRICTLY_GREATER"))
            self.assertFalse(r.appliesToNetwork)

    def test_continuous_window(self):
        result = self.collect(
            "– Desde las 15:00 horas del viernes 24 de julio, hasta las 24:00 horas del domingo 26 de julio.",
            "● La carretera N-135, entre el P.k. 45 (Burguete) y el P.k. 66,490, en ambos sentidos.",
        )
        (r,) = result.restrictions
        self.assertEqual(
            (r.dateIso, r.timeStart, r.endDateIso, r.timeEnd), ("2026-07-24", "15:00", "2026-07-26", "24:00")
        )

    def test_no_guesses_on_changed_scope_or_window(self):
        for result in (
            self.collect(WINDOW, WHOLE, scope="ADR"),
            self.collect(WHOLE),
            self.collect(WINDOW, WHOLE, "Otro evento:", WHOLE),
            self.collect(WINDOW.replace("sábado", "lunes"), WHOLE),
            self.collect(WINDOW, WHOLE.replace("ambos sentidos", "sentido sur")),
            self.collect(WINDOW, WHOLE, WINDOW),
        ):
            self.assertTrue(result.status.error)
            self.assertEqual(result.restrictions, [])
