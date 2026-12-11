from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.modal_warmup import main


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


if __name__ == "__main__":
    unittest.main()
