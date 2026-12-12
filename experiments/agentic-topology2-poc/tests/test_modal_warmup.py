from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.httpjson import HTTPStatusError
from poc.modal_warmup import main, warmup_request


class ModalWarmupTest(unittest.TestCase):
    def test_warmup_writes_redacted_evidence(self):
        response = {
            "id": "completion-warmup",
            "choices": [{"text": "READY", "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 1},
        }
        environment = {
            "MODAL_KEY": "key",
            "MODAL_SECRET": "secret",
            "TOPOLOGY2_INFERENCE_URL": "https://example.modal.run/v1/completions",
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "warmup.json"
            with (
                patch.dict("os.environ", environment, clear=True),
                patch("sys.argv", ["modal_warmup", "--output", str(output)]),
                patch("poc.modal_warmup.request_json", return_value=(200, response)),
            ):
                main()
            evidence = json.loads(output.read_text())
        self.assertEqual(evidence["http_status"], 200)
        self.assertFalse(evidence["credentials_recorded"])
        self.assertNotIn("READY", str(evidence))
        self.assertNotIn("secret", str(evidence))

    def test_warmup_retries_transient_proxy_authorization(self):
        response = {
            "id": "completion-warmup",
            "choices": [{"text": "READY", "finish_reason": "stop"}],
        }
        with (
            patch(
                "poc.modal_warmup.request_json",
                side_effect=[
                    HTTPStatusError(401, {"error": "not ready"}),
                    (200, response),
                ],
            ) as request,
            patch("poc.modal_warmup.time.sleep") as sleep,
        ):
            status, observed, attempts = warmup_request(
                "https://example.modal.run/v1/completions",
                {"Modal-Key": "key", "Modal-Secret": "secret"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(observed, response)
        self.assertEqual(attempts, 2)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(1.0)

    def test_warmup_does_not_retry_non_authorization_errors(self):
        with (
            patch(
                "poc.modal_warmup.request_json",
                side_effect=HTTPStatusError(500, {"error": "server"}),
            ) as request,
            patch("poc.modal_warmup.time.sleep") as sleep,
            self.assertRaises(HTTPStatusError),
        ):
            warmup_request(
                "https://example.modal.run/v1/completions",
                {"Modal-Key": "key", "Modal-Secret": "secret"},
            )
        request.assert_called_once()
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
