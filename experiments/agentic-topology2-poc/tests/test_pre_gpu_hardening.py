from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poc.evidence_bundle import build_bundle
from poc.pre_gpu_gate import evaluate
from poc.rca_report import build_report
from poc.zero_gpu_protocol_gate import run as run_protocol_model


class PreGpuHardeningTest(unittest.TestCase):
    def image_manifest(self, revision: str = "candidate"):
        return {
            "gpu_run": False,
            "images": {
                name: {
                    "source_revision": revision,
                    "reference": f"ghcr.io/example/{name}@sha256:{'a' * 64}",
                    "platform": "linux/amd64",
                }
                for name in ("router_epp", "substrate_ateapi")
            },
        }

    def test_evidence_bundle_excludes_logs_and_redacts_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "raw"
            destination = source / "publishable"
            source.mkdir()
            (source / "modal.log").write_text("Authorization: Bearer secret")
            (source / "report.json").write_text(
                json.dumps(
                    {
                        "status": "passed",
                        "endpoint": "https://private.modal.run",
                        "modal_secret": "ws-super-secret-value",
                    }
                )
            )
            report = build_bundle(source, destination)
            published = (destination / "report.json").read_text()
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["raw_logs_published"])
        self.assertNotIn("ws-super-secret-value", published)
        self.assertNotIn("modal.run", published)

    def test_evidence_bundle_rejects_stale_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "raw"
            destination = source / "publishable"
            destination.mkdir(parents=True)
            (destination / "stale.json").write_text("{}")
            with self.assertRaises(FileExistsError):
                build_bundle(source, destination)

    def test_rca_uses_stable_category_without_raw_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "lifecycle-report.json").write_text(
                json.dumps(
                    {
                        "status": "failed",
                        "errors": ["thunder_accounting"],
                    }
                )
            )
            report = build_report(root)
        self.assertEqual(report["primary_category"], "thunder_state_or_accounting_failure")
        self.assertEqual(report["failure_sources"], ["lifecycle"])
        self.assertFalse(report["raw_error_messages_recorded"])

    def test_rca_fails_when_no_evidence_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            report = build_report(Path(directory))
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["primary_category"], "insufficient_evidence")

    def test_integrated_gate_rejects_non_runtime_evidence(self):
        capability = {"status": "passed", "gpu_allocated": False}
        protocol_model = run_protocol_model()
        contract = json.loads(
            (Path(__file__).parents[1] / "pre-gpu-gate-config.json").read_text()
        )
        kind = {
            "status": "passed",
            "gpu_allocated": False,
            "checks": {name: True for name in contract["required_kind_checks"]},
            "emitted_metric_families": contract["required_metric_families"],
        }
        identity = {
            "name": "repo",
            "revision": "7dc5640a1234",
            "dirty": False,
            "path_recorded": False,
        }
        with (
            patch("poc.pre_gpu_gate._git_identity", return_value=identity),
            patch("poc.pre_gpu_gate._git_is_ancestor", return_value=True),
        ):
            report = evaluate(
                capability,
                protocol_model,
                kind,
                self.image_manifest("7dc5640a1234"),
                {"llmd": Path("llmd"), "router": Path("router"), "substrate": Path("substrate")},
            )
        self.assertEqual(report["status"], "failed")
        self.assertIn("runtime_gate_stage", report["errors"])
        self.assertFalse(report["gpu_allocated"])

    def test_integrated_gate_checks_all_pinned_repositories(self):
        capability = {"status": "passed", "gpu_allocated": False}
        protocol_model = run_protocol_model()
        contract = json.loads(
            (Path(__file__).parents[1] / "pre-gpu-gate-config.json").read_text()
        )
        kind = {
            "status": "passed",
            "gpu_allocated": False,
            "checks": {name: True for name in contract["required_kind_checks"]},
            "emitted_metric_families": contract["required_metric_families"],
        }
        identity = {
            "name": "repo",
            "revision": "candidate",
            "dirty": False,
            "path_recorded": False,
        }
        with (
            patch("poc.pre_gpu_gate._git_identity", return_value=identity),
            patch("poc.pre_gpu_gate._git_is_ancestor", return_value=False),
        ):
            report = evaluate(
                capability,
                protocol_model,
                kind,
                self.image_manifest(),
                {"llmd": Path("llmd"), "router": Path("router"), "substrate": Path("substrate")},
            )
        self.assertIn("llmd_candidate_revision", report["errors"])
        self.assertIn("router_candidate_revision", report["errors"])
        self.assertIn("substrate_candidate_revision", report["errors"])

    def test_integrated_gate_rejects_mutable_image(self):
        capability = {"status": "passed", "gpu_allocated": False}
        protocol_model = run_protocol_model()
        contract = json.loads(
            (Path(__file__).parents[1] / "pre-gpu-gate-config.json").read_text()
        )
        kind = {
            "status": "passed",
            "stage": "real-topology2-zero-gpu-runtime",
            "gpu_allocated": False,
            "checks": {name: True for name in contract["required_kind_checks"]},
            "emitted_metric_families": contract["required_metric_families"],
        }
        manifest = self.image_manifest()
        manifest["images"]["router_epp"]["reference"] = "ghcr.io/example/router:poc"
        identity = {
            "name": "repo",
            "revision": "candidate",
            "dirty": False,
            "path_recorded": False,
        }
        with (
            patch("poc.pre_gpu_gate._git_identity", return_value=identity),
            patch("poc.pre_gpu_gate._git_is_ancestor", return_value=True),
        ):
            report = evaluate(
                capability,
                protocol_model,
                kind,
                manifest,
                {"llmd": Path("llmd"), "router": Path("router"), "substrate": Path("substrate")},
            )
        self.assertIn("image:router_epp:immutable", report["errors"])


if __name__ == "__main__":
    unittest.main()
