"""Regression tests for SparkDeck's inference-source adapters.

Run with the repository's Python; no third-party test runner is required.
"""
import json
import unittest
from unittest.mock import Mock

from sparkdeck.sources.host import InferenceSource
from sparkdeck.sources.sparkdash import feed_snapshot
from sparkdeck.store import Store


NEMOCHONK_METRICS = b"""# NemoChonk-compatible Prometheus response
nemochonk_up 1
vllm:num_requests_running{model_name=\"NemoChonk-Nano\"} 2
vllm:num_requests_waiting{model_name=\"NemoChonk-Nano\"} 1
vllm:gpu_cache_usage_perc{model_name=\"NemoChonk-Nano\"} 0.25
vllm:prompt_tokens_total{model_name=\"NemoChonk-Nano\"} 1000
vllm:generation_tokens_total{model_name=\"NemoChonk-Nano\"} 100
vllm:prefix_cache_hits_total{model_name=\"NemoChonk-Nano\"} 8
vllm:prefix_cache_queries_total{model_name=\"NemoChonk-Nano\"} 10
nemochonk_prompt_tokens_cached_total{model_name=\"NemoChonk-Nano\"} 800
nemochonk_mtp_drafted_total{model_name=\"NemoChonk-Nano\"} 40
nemochonk_mtp_accepted_total{model_name=\"NemoChonk-Nano\"} 30
nemochonk_copy_draft_accepted_total{model_name=\"NemoChonk-Nano\"} 5
nemochonk_max_model_len{model_name=\"NemoChonk-Nano\"} 524288
nemochonk_max_slots{model_name=\"NemoChonk-Nano\"} 8
"""


NEMOCHONK_HEALTH = {
    "status": "ok",
    "device": "NVIDIA GB10",
    "max_slots": 8,
    "active_sessions": 2,
    "pending_requests": 1,
    "max_seq_len": 524288,
    "kv_used_tokens": 1048576,
    "kv_capacity_tokens": 4194304,
    "prompt_tokens_total": 1000,
    "cached_tokens_total": 800,
    "generation_tokens_total": 100,
    "prefix_cache_hits": 8,
    "prefix_cache_queries": 10,
    "mtp_drafted_total": 40,
    "mtp_accepted_total": 30,
    "copy_draft_accepted_total": 5,
}


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def fake_opener(responses):
    opener = Mock()
    opener.open.side_effect = lambda url, timeout: FakeResponse(*responses[
        url.removeprefix("http://engine.invalid")
    ])
    return opener


class InferenceSourceTests(unittest.TestCase):
    def make_source(self):
        return InferenceSource(Store(), "http://engine.invalid")

    def test_nemochonk_prometheus_metrics_populate_existing_engine_fields(self):
        source = self.make_source()
        source._feed(InferenceSource.parse_prometheus(NEMOCHONK_METRICS), 100.0)

        values = source.store.values
        self.assertEqual(values["eng.streams"], 2)
        self.assertEqual(values["eng.waiting"], 1)
        self.assertAlmostEqual(values["eng.kv"], 25.0)
        self.assertAlmostEqual(values["eng.cachehit"], 80.0)
        # Native MTP counters are accepted/drafted. Copy-draft accepted tokens
        # are not proposed tokens and cannot be added to the denominator.
        self.assertAlmostEqual(values["eng.mtp"], 75.0)
        self.assertEqual(values["eng.outtok"], 100)
        self.assertEqual(source.store.texts["eng.slots"], "2/8")

    def test_nemochonk_health_supplies_native_identity_and_capacity(self):
        source = self.make_source()
        responses = {
            "/v1/models": (200, json.dumps({"data": [{
                "id": "NemoChonk-Nano", "owned_by": "mistralai",
            }]}).encode()),
            "/health": (200, json.dumps(NEMOCHONK_HEALTH).encode()),
        }
        opener = fake_opener(responses)

        source._identity(opener)

        self.assertEqual(source.store.texts["eng.model"], "NemoChonk-Nano")
        self.assertEqual(source.store.texts["eng.version"], "NemoChonk")
        self.assertEqual(source.store.texts["eng.slots"], "2/8")
        self.assertEqual(source.store.values["eng.kv"], 25.0)

    def test_missing_version_does_not_invent_vllm_none_identity(self):
        source = self.make_source()
        responses = {
            "/v1/models": (200, json.dumps({"data": [{
                "id": "NemoChonk-Nano", "owned_by": "mistralai",
            }]}).encode()),
            "/health": (200, json.dumps(NEMOCHONK_HEALTH).encode()),
            "/version": (404, b'{"error":"not found"}'),
        }
        opener = fake_opener(responses)

        source._identity(opener)

        self.assertEqual(source.store.texts["eng.version"], "NemoChonk")


class SourcePrecedenceTests(unittest.TestCase):
    def test_direct_nemochonk_values_win_over_sparkdash_fallback(self):
        store = Store()
        store.sparkdash_connected = True
        store.set("eng.mtp", 12)
        store.set_text("eng.version", "vllm None")
        source = InferenceSource(store, "http://engine.invalid")
        source.store.set_text("eng.model", "NemoChonk-Nano", source="direct")
        source.store.set_text("eng.version", "NemoChonk", source="direct")
        source._feed(InferenceSource.parse_prometheus(NEMOCHONK_METRICS), 100.0)

        feed_snapshot(store, {"sparks": [{
            "id": "this-spark",
            "metrics": {"llm": [{
                "modelId": "stale-model", "backend": "vllm", "engineVersion": None,
                "requestsRunning": 0, "requestsWaiting": 0, "generationTps": 0,
                "totalOutputTokens": 1, "slotsActive": 0, "slotsTotal": 0,
                "kvCacheUsage": 0.99, "prefixCacheHitRate": 0.01,
                "mtpAcceptanceRate": 0.12,
            }]},
        }]})

        self.assertEqual(store.values["eng.mtp"], 75.0)
        self.assertAlmostEqual(store.values["eng.kv"], 25.0)
        self.assertEqual(store.values["eng.streams"], 2)
        self.assertEqual(store.texts["eng.model"], "NemoChonk-Nano")
        self.assertEqual(store.texts["eng.version"], "NemoChonk")
        self.assertEqual(store.texts["eng.slots"], "2/8")

    def test_sparkdash_resumes_when_direct_engine_is_offline(self):
        store = Store()
        store.set_direct_engine_online(True)
        store.set("eng.mtp", 75, source="direct")
        store.set_direct_engine_online(False)

        feed_snapshot(store, {"sparks": [{
            "id": "this-spark",
            "metrics": {"llm": [{"mtpAcceptanceRate": 0.5}]},
        }]})

        self.assertEqual(store.values["eng.mtp"], 50)


if __name__ == "__main__":
    unittest.main()
