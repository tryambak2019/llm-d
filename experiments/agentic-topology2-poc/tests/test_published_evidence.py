from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from poc.publish_kv_tier_evidence import (
    validate_publication_safety,
    verify_bundle,
)


class PublishedEvidenceTest(unittest.TestCase):
    def test_committed_bundle_verifies(self):
        evidence_dir = Path(__file__).parents[1] / "evidence/kv-tier-schema2"
        verify_bundle(evidence_dir)

    def test_operational_endpoint_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "forbidden published value"):
            validate_publication_safety(
                {"service": "https://workspace--function.example.modal.run"}
            )

    def test_operational_identifier_key_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "forbidden published key"):
            validate_publication_safety({"modal_task_ids": ["redacted"]})

    def test_hash_mismatch_is_rejected(self):
        source = Path(__file__).parents[1] / "evidence/kv-tier-schema2"
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory)
            for path in source.iterdir():
                if path.is_file():
                    (destination / path.name).write_bytes(path.read_bytes())
            report = destination / "lifecycle-1-report.json"
            report.write_text(report.read_text() + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                verify_bundle(destination)


if __name__ == "__main__":
    unittest.main()
