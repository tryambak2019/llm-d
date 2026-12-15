from __future__ import annotations

import unittest

from poc.zero_gpu_protocol_gate import run


class ZeroGpuProtocolGateTest(unittest.TestCase):
    def test_report_is_observed_and_explicitly_model_scoped(self):
        report = run()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["stage"], "zero-gpu-cross-plane-protocol-model")
        self.assertIn("no EPP or cluster", report["scope"])
        self.assertFalse(report["gpu_allocated"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(
            [operation["operation"] for operation in report["kv_operations"]],
            ["demote", "prefetch", "release"],
        )


if __name__ == "__main__":
    unittest.main()
