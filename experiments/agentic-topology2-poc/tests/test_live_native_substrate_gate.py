from __future__ import annotations

import unittest

from poc.live_native_substrate_gate import (
    LIVE_CONTRACT,
    load_live_configuration,
    sanitize_evidence,
    validate_preflight_report,
)


def passing_preflight() -> dict:
    return {
        "stage": "native-responses-zero-gpu-capability-preflight",
        "status": "passed",
        "errors": [],
        "gpu_allocated": False,
        "network_requests_made": False,
        "expected": {
            name: LIVE_CONTRACT[name]
            for name in ("model", "model_revision", "runtime_image")
        }
        | {"native_responses": LIVE_CONTRACT["native_responses"]},
    }


class LiveNativeSubstrateGateTest(unittest.TestCase):
    def test_live_configuration_requires_passing_preflight_and_proxy_auth(self):
        configuration = load_live_configuration(
            {
                "TOPOLOGY2_RESPONSES_BASE_URL": "https://example.invalid",
                "TOPOLOGY2_INFERENCE_MODEL": LIVE_CONTRACT["model"],
                "MODAL_KEY": "local-key",
                "MODAL_SECRET": "local-secret",
            },
            passing_preflight(),
        )
        self.assertEqual(configuration.base_url, "https://example.invalid")
        self.assertEqual(
            configuration.headers,
            {"Modal-Key": "local-key", "Modal-Secret": "local-secret"},
        )
        self.assertEqual(configuration.max_output_tokens, 256)
        self.assertFalse(configuration.enable_thinking)
        self.assertEqual(
            (
                configuration.temperature,
                configuration.top_p,
                configuration.top_k,
                configuration.seed,
            ),
            (0.7, 0.8, 20, 0),
        )
        self.assertNotIn("local-secret", repr(configuration))

    def test_live_configuration_rejects_paths_and_missing_credentials(self):
        with self.assertRaisesRegex(ValueError, "HTTPS origin"):
            load_live_configuration(
                {
                    "TOPOLOGY2_RESPONSES_BASE_URL": (
                        "https://example.invalid/v1/completions"
                    ),
                    "TOPOLOGY2_INFERENCE_MODEL": LIVE_CONTRACT["model"],
                },
                passing_preflight(),
            )

    def test_live_configuration_rejects_failed_or_mismatched_preflight(self):
        report = passing_preflight()
        report["expected"]["model_revision"] = "wrong"
        self.assertTrue(validate_preflight_report(report))

        report = passing_preflight()
        report["expected"]["native_responses"] = {
            **report["expected"]["native_responses"],
            "max_output_tokens": 32,
        }
        self.assertIn(
            "preflight native_responses does not match the live contract",
            validate_preflight_report(report),
        )

    def test_maintainer_report_replaces_model_text_with_hash(self):
        evidence = {
            "results": [{"continuation_output": "private model response"}],
            "status": "passed",
        }
        sanitized = sanitize_evidence(evidence)
        self.assertNotIn("continuation_output", sanitized["results"][0])
        self.assertNotIn("private model response", str(sanitized))
        self.assertEqual(
            evidence["results"][0]["continuation_output"], "private model response"
        )
        self.assertFalse(sanitized["live_endpoint"]["credentials_recorded"])


if __name__ == "__main__":
    unittest.main()
