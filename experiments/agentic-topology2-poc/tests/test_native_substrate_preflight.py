from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.native_substrate_preflight import (
    EXPECTED_SUBSTRATE_REVISION,
    SUSPENDED,
    evaluate,
)


class NativeSubstratePreflightTest(unittest.TestCase):
    def _evaluate(self, state: str = SUSPENDED) -> dict:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cli = root / "kubectl-ate"
            kubectl = root / "kubectl"
            cli.touch(mode=0o755)
            kubectl.touch(mode=0o755)

            def run(command: list[str]) -> str:
                if command[0] == "git":
                    return EXPECTED_SUBSTRATE_REVISION + "\n"
                if command[-1] == "--version":
                    return f"kubectl-ate commit={EXPECTED_SUBSTRATE_REVISION}\n"
                if "get-contexts" in command:
                    return "kind-llmd-agentic-poc\n"
                if "pods" in command:
                    return json.dumps(
                        {
                            "items": [
                                {
                                    "metadata": {"name": "ate-api-server-0"},
                                    "status": {"phase": "Running"},
                                }
                            ]
                        }
                    )
                actor = command[command.index("actor") + 1]
                return json.dumps(
                    {
                        "metadata": {"name": actor, "uid": f"uid-{actor}"},
                        "status": {"state": state},
                    }
                )

            with (
                patch(
                    "poc.native_substrate_preflight.shutil.which",
                    return_value=str(kubectl),
                ),
                patch("poc.native_substrate_preflight._run", side_effect=run),
            ):
                return evaluate(
                    ate_cli=str(cli),
                    substrate_source=root,
                    kube_context="kind-llmd-agentic-poc",
                    atespace="llm-d-agentic-topology2",
                    actor_prefix="topology2-agent",
                    actor_count=5,
                )

    def test_passing_report_binds_real_cli_context_and_suspended_actors(self):
        report = self._evaluate()
        rendered = json.dumps(report)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(len(report["observed"]["actors"]), 5)
        self.assertTrue(report["local_cluster_requests_made"])
        self.assertFalse(report["gpu_allocated"])
        self.assertFalse(report["modal_requests_made"])
        self.assertNotIn("uid-topology2-agent", rendered)
        self.assertFalse(report["ate_cli_path_recorded"])

    def test_non_suspended_actor_fails_closed(self):
        report = self._evaluate("ACTOR_STATE_RUNNING")
        self.assertEqual(report["status"], "failed")
        self.assertIn("all_actors_suspended", report["errors"])

    def test_missing_cli_fails_before_actor_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            kubectl = root / "kubectl"
            kubectl.touch(mode=0o755)

            def run(command: list[str]) -> str:
                if command[0] == "git":
                    return EXPECTED_SUBSTRATE_REVISION + "\n"
                if "get-contexts" in command:
                    return "kind-llmd-agentic-poc\n"
                if "pods" in command:
                    return '{"items": []}'
                raise AssertionError(command)

            with (
                patch(
                    "poc.native_substrate_preflight.shutil.which",
                    return_value=str(kubectl),
                ),
                patch("poc.native_substrate_preflight._run", side_effect=run),
            ):
                report = evaluate(
                    ate_cli=str(root / "missing-kubectl-ate"),
                    substrate_source=root,
                    kube_context="kind-llmd-agentic-poc",
                    atespace="llm-d-agentic-topology2",
                    actor_prefix="topology2-agent",
                    actor_count=5,
                )
        self.assertEqual(report["status"], "failed")
        self.assertIn("ate_cli_executable", report["errors"])
        self.assertEqual(report["observed"]["actors"], [])

    def test_causal_gate_uses_the_supplied_substrate_source(self):
        source = (
            Path(__file__).parents[1] / "poc/substrate_causal_gate.py"
        ).read_text()
        self.assertIn("str(substrate_source)", source)
        self.assertNotIn("/Users/", source)


if __name__ == "__main__":
    unittest.main()
