import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from pipeline.build_bundle import merge_collector_outputs
from pipeline.collectors.es_boe_collector import (
    BOE_DOC_BASE,
    _BoeDocuments,
    collect_es_boe,
)
from pipeline.http_security import SafeHttpClient

ACT = "BOE-A-2026-2147"


class BoeRecoveryTests(unittest.TestCase):
    def test_large_robots_file_is_checked_before_boe_documents(self):
        client = SafeHttpClient()
        body = b"#" + b"x" * 508000 + b"\nUser-agent: *\nDisallow: /buscar/\n"
        with patch.object(
            client, "get_bytes", return_value=SimpleNamespace(status_code=200, body=body)
        ) as get:
            self.assertFalse(client.check_robots_allowed(BOE_DOC_BASE + ACT)[0])
            self.assertEqual(get.call_args.kwargs["max_bytes"], 512 * 1024)

    def test_partial_timeout_retains_only_failed_unexpired_act(self):
        client = Mock()
        client.get_bytes.side_effect = [
            SimpleNamespace(body=b"AP-7 25 de diciembre de 2026 10:00-14:00"),
            TimeoutError(),
            TimeoutError(),
        ]
        acts = (("BOE-A-2026-1255", "DGT", "dgt_national", False), (ACT, "Navarra", "navarra", True))
        now = "2026-12-22T00:00:00Z"
        with patch("pipeline.collectors.es_boe_collector.TERRITORY_ACTS_2026", acts):
            output = collect_es_boe(client, 2026, now)
        (fresh,) = output.restrictions
        last = "2026-12-15T00:00:00Z"
        previous = replace(output.status, lastSuccessAtIso=last)
        cached = replace(fresh, id="retained", baseActId=ACT, lastVerifiedAtIso=last)
        old = [
            cached,
            replace(cached, id="expired", validUntilIso="2026-12-01"),
            replace(cached, id="revoked", dataStatus="REVOKED"),
            replace(fresh, id="superseded"),
        ]
        statuses, records = merge_collector_outputs([output], {"boe": previous}, {"boe": old}, now[:10], now)
        self.assertEqual([r.id for r in records], [fresh.id, "retained"])
        self.assertEqual((records[1].dataStatus, records[1].lastVerifiedAtIso), ("STALE", last))
        self.assertEqual(
            (statuses[0].status, statuses[0].lastSuccessAtIso, statuses[0].recordCount), ("STALE", last, 2)
        )
        self.assertIn(ACT, statuses[0].error)

    def test_timeout_switches_to_official_host_and_reuses_it(self):
        client = Mock()
        doc = SimpleNamespace(body=b"BOE")
        client.get_bytes.side_effect = [URLError(TimeoutError()), doc, doc]
        reader = _BoeDocuments(client)
        self.assertEqual(reader.read(ACT), "BOE")
        reader.read("BOE-A-2026-1255")
        self.assertEqual(
            [c.args[0] for c in client.get_bytes.call_args_list],
            [
                BOE_DOC_BASE + ACT,
                "https://boe.es/buscar/doc.php?id=" + ACT,
                "https://boe.es/buscar/doc.php?id=BOE-A-2026-1255",
            ],
        )

    def test_no_retry_after_denial_or_validation_error(self):
        for error in (
            PermissionError(),
            ValueError(),
            URLError("certificate failure"),
            HTTPError(BOE_DOC_BASE, 429, "slow down", {}, None),
        ):
            client = Mock()
            client.get_bytes.side_effect = error
            with self.assertRaises(type(error)):
                _BoeDocuments(client).read(ACT)
            client.get_bytes.assert_called_once()

    @patch("pipeline.http_security.build_opener")
    def test_both_hosts_timeout_once_each(self, opener):
        client = SafeHttpClient()
        opener.return_value.open.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            _BoeDocuments(client).read(ACT)
        calls = opener.return_value.open.call_args_list
        self.assertEqual([c.kwargs["timeout"] for c in calls], [8, 8])
        self.assertTrue(all(c.args[0].full_url.endswith("/robots.txt") for c in calls))
        opener.return_value.open.reset_mock()
        with (
            patch.object(client, "check_robots_allowed", return_value=(True, 0)),
            self.assertRaises(TimeoutError),
        ):
            _BoeDocuments(client).read(ACT)
        self.assertEqual([c.kwargs["timeout"] for c in opener.return_value.open.call_args_list], [15, 15])
