from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from poc.plot_topology2_review import render_all


class Topology2ReviewPlotsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parents[1]
        self.arguments = (
            self.root / "evidence/review-contract.json",
            self.root / "evidence/native-live-bounded/run-report.json",
            self.root / "evidence/kv-tier-schema2/lifecycle-1-report.json",
            self.root / "evidence/kv-tier-schema2/lifecycle-2-report.json",
            self.root / "evidence/kv-tier-schema2/aggregate-report.json",
            self.root / "evidence/kv-tier-schema2/experiment-config.json",
        )

    def test_review_plots_are_deterministic_and_contain_decision_values(self):
        with (
            tempfile.TemporaryDirectory() as first_directory,
            tempfile.TemporaryDirectory() as second_directory,
        ):
            first = Path(first_directory)
            second = Path(second_directory)
            render_all(*self.arguments, first)
            render_all(*self.arguments, second)
            filenames = {
                "protocol-contract-coverage.svg",
                "live-mechanism-accounting.svg",
                "kv-retention-feasibility.svg",
                "bounded-budget-utilization.svg",
                "MANIFEST.json",
            }
            self.assertEqual({path.name for path in first.iterdir()}, filenames)
            for filename in filenames:
                self.assertEqual(
                    (first / filename).read_bytes(),
                    (second / filename).read_bytes(),
                )

            protocol = (first / "protocol-contract-coverage.svg").read_text()
            live = (first / "live-mechanism-accounting.svg").read_text()
            retention = (first / "kv-retention-feasibility.svg").read_text()
            budget = (first / "bounded-budget-utilization.svg").read_text()
        self.assertIn("0 verified · 6 partial · 3 missing", protocol)
        self.assertIn("Actor worker 5.061s", live)
        self.assertIn("Lifecycle overhead 8.753s", live)
        self.assertIn("0.332", retention)
        self.assertIn("0.503", retention)
        self.assertIn("8,128 external-hit tokens", retention)
        self.assertIn("40.3%", budget)
        self.assertIn("44.6%", budget)
        self.assertIn("40.6%", budget)

    def test_review_plots_contain_no_operational_values(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            render_all(*self.arguments, output)
            rendered = "\n".join(
                path.read_text(encoding="utf-8") for path in output.iterdir()
            )
        for forbidden in (
            "modal" + ".run",
            "/" + "Users/",
            "MODAL" + "_KEY",
            "MODAL" + "_SECRET",
            "chatcmpl-" + "tool-",
            "GPU" + "-",
        ):
            self.assertNotIn(forbidden, rendered)

    def test_committed_review_plots_match_the_generator(self):
        committed = self.root / "evidence/review-plots"
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            render_all(*self.arguments, generated)
            for path in generated.iterdir():
                self.assertEqual(
                    path.read_bytes(),
                    (committed / path.name).read_bytes(),
                    path.name,
                )

    def test_review_embeds_every_decision_plot_and_the_topology1_baseline(self):
        review = (self.root / "REVIEW.md").read_text(encoding="utf-8")
        for reference in (
            "../agentic-lifecycle-poc/artifacts/modal-topology1-actors/"
            "topology1-resource-latency-tradeoff.svg",
            "evidence/review-plots/protocol-contract-coverage.svg",
            "evidence/review-plots/live-mechanism-accounting.svg",
            "evidence/review-plots/kv-retention-feasibility.svg",
            "evidence/review-plots/bounded-budget-utilization.svg",
        ):
            self.assertIn(reference, review)


if __name__ == "__main__":
    unittest.main()
