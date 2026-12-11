from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.live_config import DEFAULT_RUNTIME_IMAGE, public_config, validate_config
from poc.substrate_experiment import openai_inference


class LiveConfigTest(unittest.TestCase):
    def test_public_config_is_pinned_and_contains_no_secret(self):
        with patch.dict(
            "os.environ",
            {"MODAL_KEY": "do-not-record", "MODAL_SECRET": "do-not-record"},
            clear=True,
        ):
            config = public_config("https://example.modal.run/v1/completions")
        rendered = str(config)
        self.assertEqual(config["modal"]["image"], DEFAULT_RUNTIME_IMAGE)
        self.assertNotIn("do-not-record", rendered)
        self.assertFalse(config["rca"]["secrets_recorded"])

    def test_live_preflight_requires_endpoint_and_both_credentials(self):
        with patch.dict("os.environ", {}, clear=True):
            config = public_config()
            errors = validate_config(config, require_live=True)
        self.assertIn("MODAL_KEY and MODAL_SECRET are both required", errors)
        self.assertTrue(any("HTTPS endpoint" in error for error in errors))

    def test_live_preflight_accepts_bounded_configuration(self):
        environment = {
            "MODAL_KEY": "key",
            "MODAL_SECRET": "secret",
            "TOPOLOGY2_INFERENCE_URL": "https://example.modal.run/v1/completions",
        }
        with patch.dict("os.environ", environment, clear=True):
            config = public_config(environment["TOPOLOGY2_INFERENCE_URL"])
            errors = validate_config(config, require_live=True)
        self.assertEqual(errors, [])

    def test_inference_emits_redacted_rca_events(self):
        with tempfile.TemporaryDirectory() as directory:
            event_log = Path(directory) / "events.jsonl"
            response = {
                "id": "completion-1",
                "choices": [{"text": "ok", "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
            with (
                patch.dict("os.environ", {"TOPOLOGY2_EVENT_LOG": str(event_log)}),
                patch(
                    "poc.substrate_experiment.request_json",
                    return_value=(200, response),
                ) as request,
            ):
                infer = openai_inference(
                    "https://example.modal.run/v1/completions",
                    "model",
                    "key",
                    "secret",
                    32,
                    0,
                    180,
                )
                self.assertEqual(infer("tenant", "session", "request", "prompt"), "ok")
            records = event_log.read_text()
            self.assertIn("modal_inference_completed", records)
            self.assertNotIn("secret", records)
            self.assertNotIn("https://", records)
            self.assertEqual(request.call_args.kwargs["timeout"], 180)


if __name__ == "__main__":
    unittest.main()
