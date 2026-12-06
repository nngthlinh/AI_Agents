"""Offline tests for Step 3 (pipeline cumulative catalog/fingerprints + build_notebook hash-pinning)."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from openpyxl import load_workbook

from scripts.build_notebook import build_all, verify_bundle
from src.agents import JobHunterPipeline, JsonApiConnector, SourceSeed
from src.core.dashboard_store import DashboardStore


def _chat_resp(obj: dict) -> tuple[int, dict]:
    return 200, {
        "model": "claude-opus-5",
        "choices": [
            {
                "message": {"role": "assistant", "content": json.dumps(obj, ensure_ascii=False)},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75},
    }


class PipelineCumulativeCatalogTests(unittest.TestCase):
    def test_full_fingerprints_and_multiday_cumulative_jobs_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_dir = root / "Profile"
            output_dir = root / "output"
            profile_dir.mkdir()
            (profile_dir / "cv.md").write_text("MSc AI, PyTorch, PDEs.", encoding="utf-8")

            day1_payload = {
                "jobs": [
                    {
                        "organization": "TU Delft",
                        "title": "PhD SciML",
                        "role_type": "PhD",
                        "tracks": ["AI_RESEARCH"],
                        "country": "Netherlands",
                        "professor_or_group": "Prof. A",
                        "description": "SciML PhD",
                        "source_url": "https://tudelft.example/1",
                        "application_url": "https://apply.tudelft.example/1",
                        "deadline": "2026-12-30",
                    },
                    {
                        # Same job with extra internal whitespace in description -> Discovery passes both, Curator collapses & drops duplicate
                        "organization": "TU Delft",
                        "title": "PhD SciML",
                        "role_type": "PhD",
                        "tracks": ["AI_RESEARCH"],
                        "country": "Netherlands",
                        "professor_or_group": "Prof. A",
                        "description": "SciML   PhD",
                        "source_url": "https://tudelft.example/1?utm=feed",
                        "application_url": "https://apply.tudelft.example/1",
                        "deadline": "2026-12-30",
                    },
                    {
                        "organization": "RetailCorp",
                        "title": "Sales Intern",
                        "role_type": "Industry",
                        "tracks": ["SALES"],
                        "country": "Germany",
                        "description": "B2B sales",
                        "source_url": "https://retail.example/2",
                        "application_url": "https://apply.retail.example/2",
                        "deadline": "2026-12-30",
                    },
                ]
            }
            day2_payload = {
                "jobs": [
                    *day1_payload["jobs"],
                    {
                        "organization": "ETH Zurich",
                        "title": "PhD Robotics",
                        "role_type": "PhD",
                        "tracks": ["AI_RESEARCH"],
                        "country": "Switzerland",
                        "professor_or_group": "Prof. C",
                        "description": "Control & RL",
                        "source_url": "https://ethz.example/3",
                        "application_url": "https://apply.ethz.example/3",
                        "deadline": "2026-12-30",
                    },
                ]
            }
            active_payload = {"data": day1_payload}
            matcher_calls = []

            def fetcher(url):
                return 200, json.dumps(active_payload["data"]).encode("utf-8"), "application/json"

            def transport(url, headers, payload, timeout, follow_redirects):
                sys_msg = payload["messages"][0]["content"]
                user_msg = payload["messages"][1]["content"]
                if "synthesize strictly grounded facts" in sys_msg:
                    return _chat_resp({
                        "disciplines": ["AI"],
                        "core_knowledge": ["PyTorch"],
                        "specializations": ["SciML"],
                        "strengths": ["Research"],
                        "gaps": [],
                        "verified_facts": {"degree": "MSc"},
                        "profile_policies": {},
                    })
                if "Profile & Match Expert" in sys_msg:
                    job = json.loads(user_msg)["job"]
                    matcher_calls.append(job["title"])
                    if "Sales" in job["title"]:
                        return _chat_resp({
                            "fit_score": 10,
                            "shortlisted": False,
                            "match_reason": "Không khớp chuyên môn.",
                            "uncertainty": "Thấp",
                            "missing_info": "",
                            "published_criteria": "Sales",
                            "expert_assessment": "Not technical.",
                        })
                    return _chat_resp({
                        "fit_score": 89,
                        "shortlisted": True,
                        "match_reason": "Khớp mạnh.",
                        "uncertainty": "Thấp",
                        "missing_info": "",
                        "published_criteria": "MSc",
                        "expert_assessment": "Strong fit.",
                    })
                if "Writer Mentor" in sys_msg:
                    return _chat_resp({
                        "language": "English",
                        "documents": {"cv.md": "CV", "cover_letter.md": "Letter", "answers.md": "Ans"},
                        "why_me_evidence": ["Thesis"],
                        "rebuttal": "",
                        "missing_user_facts": [],
                    })
                return _chat_resp({
                    "reviewer_persona": "Professor",
                    "approved": True,
                    "missing_user_facts": [],
                    "verdict_summary": "Đạt yêu cầu.",
                    "critical_issues": [],
                    "revision_requests": [],
                    "remaining_limitations": [],
                })

            pipeline = JobHunterPipeline(
                output_dir=output_dir,
                profile_dir=profile_dir,
                api_key_provider=lambda: "mock-key",
                transport=transport,
                http_fetcher=fetcher,
                connectors=[JsonApiConnector(SourceSeed("eu", "EU", "https://seed.example/json", "json_api"))],
            )
            pipeline.approval_gate.record_approval(run_id="*", approved=True)
            summary = pipeline.synthesize_profile_for_confirmation(approval_run_id="*")
            pipeline.confirm_profile(expected_digest=summary["profile_digest"])

            day1 = pipeline.run(run_id="day1", today=date(2026, 12, 6))
            self.assertEqual(day1["status"], "COMPLETED")
            self.assertEqual(len(day1["discovered_candidates"]), 3)
            self.assertEqual(len(day1["curated_jobs"]), 2)
            # All 3 discovery fingerprints + curated fingerprints must be recorded (not truncated by zip).
            history = pipeline.history_store.load()
            for cand in day1["discovered_candidates"]:
                self.assertIn(cand["discovery_fingerprint"], history["seen_fingerprints"])
            for cur in day1["curated_jobs"]:
                self.assertIn(cur["fingerprint"], history["seen_fingerprints"])
            self.assertEqual(len(matcher_calls), 2)

            # Day 2 without manual existing_jobs: must keep Day 1 jobs & only evaluate the 1 new job.
            active_payload["data"] = day2_payload
            matcher_calls.clear()
            day2 = pipeline.run(run_id="day2", today=date(2026, 12, 7))
            self.assertEqual(day2["status"], "COMPLETED")
            self.assertEqual(matcher_calls, ["PhD Robotics"])

            wb = load_workbook(output_dir / "Job_Review.xlsx")
            try:
                self.assertEqual(wb["All_Jobs"].max_row, 4)  # 3 cumulative jobs + header
                self.assertEqual(wb["Shortlist"].max_row, 3)  # 2 shortlisted + header
                self.assertEqual(wb["Low_Match"].max_row, 2)  # 1 low match + header
            finally:
                wb.close()

            dash = DashboardStore(output_dir, output_dir).state()
            self.assertEqual(dash["stats"]["total"], 3)
            self.assertEqual(dash["stats"]["shortlist"], 2)


class BuildNotebookTests(unittest.TestCase):
    def test_notebook_syntax_and_hash_pinned_bundle(self):
        repo_root = Path(__file__).resolve().parents[1]
        notebook_file = repo_root / "notebooks" / "AI_Job_Hunter_Colab_Agent.ipynb"
        manifest_file = repo_root / "dist" / "bundle_manifest.json"
        bundle_zip = repo_root / "dist" / "ai_job_hunter_bundle.zip"

        self.assertTrue(notebook_file.is_file(), "Generated notebook missing")
        self.assertTrue(manifest_file.is_file(), "Generated bundle_manifest.json missing")
        self.assertTrue(bundle_zip.is_file(), "Generated ai_job_hunter_bundle.zip missing")

        nb = json.loads(notebook_file.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

        self.assertEqual(nb["nbformat"], 4)
        self.assertEqual(nb["metadata"]["ai_job_hunter"]["bundle_sha256"], manifest["bundle_sha256"])
        self.assertEqual(nb["metadata"]["ai_job_hunter"]["code_fingerprint"], manifest["code_fingerprint"])

        code_cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
        self.assertEqual(len(code_cells), 4)
        for idx, cell in enumerate(code_cells, start=1):
            src = "".join(cell["source"])
            compile(src, f"colab_cell_{idx}.py", "exec")

        cell1_src = "".join(code_cells[0]["source"])
        self.assertIn(manifest["bundle_sha256"], cell1_src)
        self.assertIn(manifest["code_fingerprint"], cell1_src)

        # Code-only bundle: no Profile, secrets, tests, notebooks, or __pycache__.
        with zipfile.ZipFile(bundle_zip, "r") as zf:
            names = zf.namelist()
        self.assertIn("requirements.txt", names)
        self.assertIn("src/config.py", names)
        self.assertIn("src/agents/pipeline.py", names)
        self.assertIn("dashboard/index.html", names)
        for forbidden in ("Profile", "tests/", "notebooks/", "__pycache__", "TEAMSOCLO_API_KEY", ".xlsx"):
            self.assertFalse(any(forbidden in n for n in names), f"Forbidden entry in bundle: {forbidden}")

    def test_build_is_deterministic_and_detects_tampering(self):
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            res1 = build_all(repo_root, notebook_path=t / "nb1.ipynb", bundle_dir=t / "b1")
            res2 = build_all(repo_root, notebook_path=t / "nb2.ipynb", bundle_dir=t / "b2")
            self.assertEqual(res1["bundle_sha256"], res2["bundle_sha256"])
            self.assertEqual(res1["code_fingerprint"], res2["code_fingerprint"])

            # Clean verification succeeds.
            verified = verify_bundle(
                Path(res1["bundle_zip"]),
                Path(res1["manifest_path"]),
                t / "unpacked_ok",
                expected_bundle_sha256=res1["bundle_sha256"],
                expected_code_fingerprint=res1["code_fingerprint"],
            )
            self.assertEqual(verified["bundle_sha256"], res1["bundle_sha256"])
            self.assertTrue((t / "unpacked_ok" / "src" / "config.py").is_file())

            # Tamper 1: modify manifest bundle_sha256 -> fails.
            bad_manifest = json.loads(Path(res1["manifest_path"]).read_text(encoding="utf-8"))
            bad_manifest["bundle_sha256"] = "0" * 64
            bad_manifest_path = t / "b1" / "bad_manifest.json"
            bad_manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                verify_bundle(
                    Path(res1["bundle_zip"]),
                    bad_manifest_path,
                    t / "unpacked_fail_1",
                    expected_bundle_sha256=res1["bundle_sha256"],
                    expected_code_fingerprint=res1["code_fingerprint"],
                )

            # Tamper 2: modify zip bytes -> fails.
            tampered_zip = t / "b1" / "tampered.zip"
            tampered_zip.write_bytes(Path(res1["bundle_zip"]).read_bytes() + b"tamper")
            with self.assertRaises(RuntimeError):
                verify_bundle(
                    tampered_zip,
                    Path(res1["manifest_path"]),
                    t / "unpacked_fail_2",
                    expected_bundle_sha256=res1["bundle_sha256"],
                    expected_code_fingerprint=res1["code_fingerprint"],
                )

            # Tamper 3: replace file inside zip and update bundle_sha256 only (code_fingerprint still catches).
            repacked = t / "b1" / "repacked.zip"
            with zipfile.ZipFile(res1["bundle_zip"], "r") as zin, zipfile.ZipFile(repacked, "w") as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "requirements.txt":
                        data = data + b"\n# injected\n"
                    zout.writestr(item, data)
            with self.assertRaises(RuntimeError):
                verify_bundle(
                    repacked,
                    Path(res1["manifest_path"]),
                    t / "unpacked_fail_3",
                    expected_bundle_sha256=res1["bundle_sha256"],
                    expected_code_fingerprint=res1["code_fingerprint"],
                )


if __name__ == "__main__":
    unittest.main()
