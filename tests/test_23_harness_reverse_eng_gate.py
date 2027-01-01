from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import doctor_repo
import export_ais_pack as ais


class HarnessGate(unittest.TestCase):
    def test_protocol_and_fail_closed_sample(self):
        protocol = "docs/HARNESS_REVERSE_ENG_PROTOCOL.md"
        self.assertIn(protocol, (ROOT / "AGENTS.md").read_text())
        for gate in ("HARD_PROBLEM_RADAR", "REVERSE_ENG_FIRST", "ESCALATION_QUEUE", "CHUNK_PROVENANCE_GATE"):
            self.assertIn(gate, (ROOT / protocol).read_text())
        self.assertEqual(doctor_repo.check_provenance(), [])
        with patch("mangroo.storage.chunker.chunk_document", return_value={"parents": [{}]}):
            self.assertTrue(doctor_repo.check_provenance())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(len(doctor_repo.check_provenance(Path(tmp))), 3)

    def test_pending_only_and_reference_listing(self):
        snap = ais.collect_snapshot(ROOT, run_eval=False)
        for text in (ais.render_pack(snap), ais._render_playground_bundle(ROOT, snap)):
            start = text[:1200]
            for item in ("실 API 키", "sqlite-vec", "휴대폰 QR", "global_eai_or_kr.md"):
                self.assertIn(item, start)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            path = root / "docs/ESCALATION_QUEUE.md"
            path.write_text("## 미해결\n현재 요청\n## 해결\n완료된 요청")
            self.assertNotIn("완료된 요청", ais._handoff(root))
            path.write_text("## 미해결\n/" + "Users/" + "demo/example")
            with self.assertRaises(ValueError):
                ais._handoff(root)
