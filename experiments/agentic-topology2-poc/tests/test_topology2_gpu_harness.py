from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from poc import topology2_gpu_authorization as authorization
from poc.topology2_gpu_evidence import build_bundle
from poc.topology2_gpu_lifecycle import (
    validate_cleanup,
    validate_deployment,
    validate_signals,
)
from poc.topology2_gpu_rca import build_report


ROOT = Path(__file__).parents[1]
CONFIG = json.loads((ROOT / "topology2-gpu-config.json").read_text())
DIGEST = "ghcr.io/example/component@sha256:" + "a" * 64


def passing_config() -> dict:
    value = json.loads(json.dumps(CONFIG))
    value["gpu_run_authorized"] = True
    value["runtime_image"] = DIGEST
    value["bridge_image"] = DIGEST
    return value


def integrated(config: dict) -> dict:
    return {
        "stage": "integrated-topology2-pre-gpu-gate",
        "status": "passed",
        "errors": [],
        "gpu_allocated": False,
        "checks": {"protocol": True, "runtime": True},
        "image_references": {
            "router_epp": config["router_image"],
            "substrate_ateapi": config["substrate_image"],
        },
        "source_identities": {
            "router": {"revision": config["source_revisions"]["router"]},
            "substrate": {"revision": config["source_revisions"]["substrate"]},
        },
    }


class AuthorizationTests(unittest.TestCase):
    @mock.patch.object(authorization, "_git", return_value="")
    @mock.patch.object(authorization.subprocess, "run")
    def test_unpinned_config_is_fail_closed(self, run, _git):
        run.return_value.returncode = 1
        config = passing_config()
        config["gpu_run_authorized"] = False
        config["runtime_image"] = ""
        config["bridge_image"] = ""
        result = authorization.evaluate(
            config,
            integrated(config),
            {"stage": "deployed-topology2-zero-gpu-integration", "status": "passed", "checks": {"x": True, "gpu_workload_scheduled": False}, "first_principles_acceptance": {"no_gpu": True}},
            {"llmd": ROOT, "router": ROOT, "substrate": ROOT},
            report_age_seconds=1,
        )
        self.assertEqual(result["status"], "failed")
        self.assertIn("explicit_config_authorization", result["errors"])
        self.assertIn("immutable_runtime_image", result["errors"])

    @mock.patch.object(authorization, "_git", side_effect=lambda _path, *args: "" if args[0] == "status" else "head")
    @mock.patch.object(authorization.subprocess, "run")
    def test_complete_contract_passes(self, run, _git):
        run.return_value.returncode = 0
        config = passing_config()
        result = authorization.evaluate(
            config,
            integrated(config),
            {"stage": "deployed-topology2-zero-gpu-integration", "status": "passed", "checks": {"deployed": True, "gpu_workload_scheduled": False}, "first_principles_acceptance": {"no_gpu": True}},
            {"llmd": ROOT, "router": ROOT, "substrate": ROOT},
            report_age_seconds=1,
        )
        self.assertEqual(result["status"], "passed", result["errors"])

    @mock.patch.object(authorization, "_git", return_value="")
    @mock.patch.object(authorization.subprocess, "run")
    def test_forged_shallow_preflight_fails(self, run, _git):
        run.return_value.returncode = 1
        config = passing_config()
        result = authorization.evaluate(
            config,
            {"stage": "integrated-topology2-pre-gpu-gate", "status": "passed", "gpu_allocated": False},
            {},
            {"llmd": ROOT, "router": ROOT, "substrate": ROOT},
            report_age_seconds=1,
        )
        self.assertEqual(result["status"], "failed")
        self.assertIn("all_integrated_checks_true", result["errors"])


class LifecycleTests(unittest.TestCase):
    def test_deployment_requires_scale_zero_and_no_secrets(self):
        config = passing_config()
        function = {
            "app_id": "ap-test", "object_id": "fu-test", "name": config["function"],
            "gpus": [["L4", 1]], "cpu": [8.0, 8.0], "memory_mib": 45056,
            "timeout": 900, "max_containers": 1, "min_containers": 0,
            "buffer_containers": 0, "secrets": [],
            "web_info": {"unauthenticated": False, "web_url": "https://example.invalid"},
        }
        result = validate_deployment(config, function, [{"app_id": "ap-test", "state": "deployed", "tasks": 0}], [])
        self.assertEqual(result["status"], "passed", result["errors"])
        function["secrets"] = ["bad"]
        self.assertIn("no_attached_secrets", validate_deployment(config, function, [], [1])["errors"])

    def test_signals_require_real_principal_and_all_four_kinds(self):
        config = passing_config()
        principal = {"ID": "spiffe://cluster.local/ns/topology2-cpu-gate/sa/topology2-cpu-gate-epp"}
        rows = []
        for kind in ("session_waits", "inference_pool_saturation", "tool_call_started", "turn_ended"):
            decisions = []
            if kind == "session_waits": decisions = [{"action": "suspend", "reason": "model_wait"}]
            if kind == "tool_call_started": decisions = [{"action": "resume", "reason": "tool_call"}]
            rows.append({"req": {"actor_uid": config["actor"]["uid"], "kind": kind}, "resp": {"decisions": decisions}, "principal": principal, "err": None})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "signals.jsonl"
            path.write_text("\n".join(json.dumps(row) for row in rows))
            self.assertEqual(validate_signals(config, path)["status"], "passed")

    def test_cleanup_requires_zero_containers_and_bridge_absence(self):
        result = validate_cleanup([], [], "ap-x", False)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(validate_cleanup([], [{}], "ap-x", True)["status"], "failed")


class EvidenceAndRCATests(unittest.TestCase):
    def test_publication_is_allowlisted_redacted_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"; destination = Path(directory) / "published"
            source.mkdir()
            for name in ("authorization-report.json", "cleanup-report.json", "rca-report.json"):
                (source / name).write_text(json.dumps({"status": "passed", "app_id": "ap-sensitive", "endpoint": "https://private", "token": "secret"}))
            (source / "modal.local.log").write_text("must not publish")
            report = build_bundle(source, destination, ["authorization-report.json", "cleanup-report.json", "rca-report.json"])
            self.assertEqual(report["status"], "passed")
            self.assertFalse((destination / "modal.local.log").exists())
            published = (destination / "authorization-report.json").read_text()
            self.assertNotIn("ap-sensitive", published)
            self.assertNotIn("https://private", published)
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((destination / "authorization-report.json").stat().st_mode), 0o600)

    def test_rca_runs_on_early_authorization_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "authorization-report.json").write_text(json.dumps({"status": "failed", "errors": ["image_provenance"]}))
            (root / "cleanup-report.json").write_text(json.dumps({"status": "passed", "errors": []}))
            result = build_report(root)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["primary_category"], "authorization_or_provenance_failure")


class SeparationTests(unittest.TestCase):
    def test_runner_establishes_finalizer_before_deployment(self):
        runner = (ROOT / "scripts/run-topology2-gpu-bounded.sh").read_text()
        self.assertLess(runner.index("trap finalize EXIT"), runner.index('"${modal[@]}" deploy'))
        self.assertIn("topology2_gpu_rca", runner)
        self.assertIn("topology2_gpu_evidence", runner)
        self.assertIn("sleep \"$max_gpu_seconds\"", runner)
        self.assertNotIn("serve_topology1", runner)

    def test_modal_app_is_inference_only(self):
        source = (ROOT / "modal_topology2.py").read_text()
        self.assertIn("serve_topology2_inference", source)
        self.assertIn('"control_plane_embedded": False', source)
        self.assertNotIn("llm-d-epp", source)
        self.assertNotIn("serve_topology1", source)


if __name__ == "__main__":
    unittest.main()
