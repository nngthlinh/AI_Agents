"""Offline tests for v2 isolation, Discovery pagination/detail/seeds, Profile drift check, and dashboard alignment."""
from __future__ import annotations

from datetime import date
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from src.agents import (
    ChatCompletionsClient,
    DiscoveryScout,
    HtmlPortalConnector,
    JobHunterPipeline,
    JsonApiConnector,
    ProfileConfirmationRequiredError,
    SourceSeed,
    load_source_seeds,
)
from src.agents.discovery import DEFAULT_EU_SEEDS, default_http_fetcher
from src.agents.llm_client import LLMTimeoutError
from src.config import (
    ApiConfig,
    COLAB_OUTPUT_DIR,
    COLAB_PROFILE_DIR,
    LOCAL_PROFILE_DIR,
    load_config,
)
from src.core.dashboard_server import DashboardServer
from src.core.export import write_or_refresh_workbook


def _chat_resp(obj: dict | list) -> tuple[int, dict]:
    return 200, {
        "model": "claude-opus-5",
        "choices": [
            {
                "message": {"role": "assistant", "content": json.dumps(obj, ensure_ascii=False)},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
    }


class IsolationAndDriftTests(unittest.TestCase):
    def test_independent_profile_paths_in_config_and_notebook(self):
        cfg = load_config()
        self.assertEqual(cfg.paths.local_profile_dir, LOCAL_PROFILE_DIR)
        self.assertEqual(LOCAL_PROFILE_DIR, r"G:\My Drive\AI_Agents(2)\Profile")
        self.assertEqual(cfg.paths.colab_profile_dir, COLAB_PROFILE_DIR)
        self.assertEqual(COLAB_PROFILE_DIR, "/content/drive/MyDrive/AI_Agents(2)/Profile")
        self.assertEqual(COLAB_OUTPUT_DIR, "/content/drive/MyDrive/AI_Agents(2)/output")

        repo_root = Path(__file__).resolve().parents[1]
        nb = json.loads((repo_root / "notebooks" / "AI_Job_Hunter_Colab_Agent.ipynb").read_text(encoding="utf-8"))
        all_sources = "\n".join("".join(c["source"]) for c in nb["cells"])
        self.assertIn("/content/drive/MyDrive/AI_Agents(2)/Profile", all_sources)
        self.assertNotIn("/content/drive/MyDrive/AI_Agents/Profile", all_sources)
        self.assertIn("require_confirmed(profile_dir=PROFILE_DIR)", all_sources)

    def test_profile_drift_stops_pipeline_and_warns_cell3(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_dir = root / "Profile"
            output_dir = root / "output"
            profile_dir.mkdir()
            cv_file = profile_dir / "cv.md"
            cv_file.write_text("MSc AI, PyTorch", encoding="utf-8")

            def transport(url, headers, payload, timeout, follow_redirects):
                return _chat_resp({
                    "disciplines": ["AI"],
                    "core_knowledge": ["PyTorch"],
                    "specializations": ["ML"],
                    "strengths": ["Python"],
                    "gaps": [],
                    "verified_facts": {"degree": "MSc"},
                    "profile_policies": {},
                })

            pipeline = JobHunterPipeline(
                output_dir=output_dir,
                profile_dir=profile_dir,
                api_key_provider=lambda: "mock-key",
                transport=transport,
            )
            pipeline.approval_gate.record_approval(run_id="*", approved=True)
            summary = pipeline.synthesize_profile_for_confirmation(approval_run_id="*")
            pipeline.confirm_profile(expected_digest=summary["profile_digest"])

            # Simulate user editing Profile/ AFTER Cell 3 confirmation
            cv_file.write_text("MSc AI, PyTorch, JAX (updated)", encoding="utf-8")

            with self.assertRaises(ProfileConfirmationRequiredError) as ctx:
                pipeline.run(run_id="drift_run", today=date(2026, 12, 6))
            self.assertIn("Cell 3", str(ctx.exception))


class PracticalDiscoveryTests(unittest.TestCase):
    def test_sources_seeds_json_and_json_api_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            seeds_path = Path(tmp) / "sources_seeds.json"
            seeds_path.write_text(
                json.dumps({
                    "replace_defaults": True,
                    "seeds": [
                        {
                            "source_id": "custom_api",
                            "name": "Custom EU Portal",
                            "url": "https://portal.example/api?page=1",
                            "connector_type": "json_api",
                            "max_pages": 3,
                        }
                    ],
                }),
                encoding="utf-8",
            )
            seeds = load_source_seeds(seeds_path)
            self.assertEqual(len(seeds), 1)
            self.assertEqual(seeds[0].source_id, "custom_api")

            def fetcher(url):
                if "page=1" in url:
                    return 200, json.dumps({
                        "jobs": [{
                            "organization": "Univ 1",
                            "title": "PhD 1",
                            "description": "Research 1",
                            "source_url": "https://portal.example/j/1",
                            "application_url": "https://portal.example/apply/1",
                        }],
                        "next": "/api?page=2",
                    }).encode("utf-8"), "application/json"
                return 200, json.dumps({
                    "jobs": [{
                        "organization": "Univ 2",
                        "title": "PhD 2",
                        "description": "Research 2",
                        "source_url": "https://portal.example/j/2",
                        "application_url": "https://portal.example/apply/2",
                    }],
                    "next": None,
                }).encode("utf-8"), "application/json"

            scout = DiscoveryScout(fetcher=fetcher, seeds_file=seeds_path)
            res = scout.run(is_first_run=True, first_day_target=500)
            self.assertEqual(res.new_verified_count, 2)
            self.assertEqual([c["title"] for c in res.candidates], ["PhD 1", "PhD 2"])

    def test_html_pagination_detail_links_and_clean_long_text(self):
        long_noise = ("<nav>Menu item</nav>" * 500) + "<script>var x=1;</script>"
        page1_html = f"""
        <html><head><link rel="next" href="/jobs?page=2"></head><body>
        {long_noise}
        <a href="/jobs/phd-sciml">PhD SciML</a>
        </body></html>
        """.encode("utf-8")
        page2_html = b'<html><body><a href="/jobs/ml-eng">ML Engineer</a></body></html>'
        detail1_html = (
            b'<html><script type="application/ld+json">'
            b'{"@type":"JobPosting","title":"PhD SciML","description":"PDE + ML"}'
            b'</script></html>'
        )
        # Detail 2 has NO JSON-LD and >12000 chars of HTML noise -> exercises clean text + LLM extraction
        detail2_html = (
            "<html><body>"
            + ("<div class='sidebar'>Navigation filler text</div>" * 400)
            + "<main><h1>ML Engineer at EuroLab</h1><p>Build scalable inference systems in Munich.</p></main>"
            + "</body></html>"
        ).encode("utf-8")

        def fetcher(url):
            if url == "https://uni.example/jobs":
                return 200, page1_html, "text/html"
            if url == "https://uni.example/jobs?page=2":
                return 200, page2_html, "text/html"
            if url == "https://uni.example/jobs/phd-sciml":
                return 200, detail1_html, "text/html"
            if url == "https://uni.example/jobs/ml-eng":
                return 200, detail2_html, "text/html"
            return 404, b"", ""

        class StubLLM:
            def complete_json(self, *, model, messages):
                user_text = messages[1]["content"]
                # Verify noise scripts/tags stripped and actual main job text preserved beyond 12000 raw HTML chars
                assert "Build scalable inference systems in Munich." in user_text
                assert "var x=1" not in user_text
                return ([{
                    "organization": "EuroLab",
                    "title": "ML Engineer",
                    "role_type": "Industry",
                    "country": "Germany",
                    "description": "Build scalable inference systems in Munich.",
                    "application_url": "https://uni.example/jobs/ml-eng",
                }], None)

        connector = HtmlPortalConnector(SourceSeed(
            source_id="uni_html",
            name="Uni Portal",
            url="https://uni.example/jobs",
            connector_type="html",
            organization="Uni Example",
            max_pages=2,
            follow_detail_links=True,
            max_detail_links=5,
        ))
        items = connector.fetch_postings(fetcher=fetcher, llm_client=StubLLM(), model="claude-opus-5")
        self.assertEqual([i["title"] for i in items], ["PhD SciML", "ML Engineer"])
        self.assertEqual(items[0]["source_url"], "https://uni.example/jobs/phd-sciml")
        self.assertEqual(items[1]["source_url"], "https://uni.example/jobs/ml-eng")

    def test_empty_and_invalid_sources_seeds_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "output"
            prof_dir = root / "Profile"
            out_dir.mkdir()
            prof_dir.mkdir()
            seeds_path = out_dir / "sources_seeds.json"

            # 0-byte empty file falls back to DEFAULT_EU_SEEDS and does not crash JobHunterPipeline init
            seeds_path.write_text("", encoding="utf-8")
            self.assertEqual(load_source_seeds(seeds_path), list(DEFAULT_EU_SEEDS))
            pipeline = JobHunterPipeline(
                output_dir=out_dir,
                profile_dir=prof_dir,
                api_key_provider=lambda: "mock-key",
            )
            self.assertEqual(
                [c.seed.source_id for c in pipeline.scout.connectors],
                [s.source_id for s in DEFAULT_EU_SEEDS],
            )

            # Whitespace / UTF-8 BOM only also falls back to DEFAULT_EU_SEEDS
            seeds_path.write_bytes(b"\xef\xbb\xbf   \n\t ")
            self.assertEqual(load_source_seeds(seeds_path), list(DEFAULT_EU_SEEDS))

            # Malformed non-empty JSON raises a clear ValueError
            seeds_path.write_text("{bad json", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_source_seeds(seeds_path)
            self.assertIn("sources_seeds.json", str(ctx.exception))

    def test_html_connector_skips_invalid_model_json_chunk_and_resumes_discovery_per_seed(self):
        long_text = "Open positions at Example Lab. " * 10
        html_no_jsonld = f"<html><body><main>{long_text}</main></body></html>".encode("utf-8")
        json_seed_payload = json.dumps({
            "jobs": [{
                "organization": "ETH Zurich",
                "title": "PhD AI4Science",
                "description": "SciML research position.",
                "source_url": "https://ethz.example/phd-1",
                "application_url": "https://ethz.example/apply/1",
            }]
        }).encode("utf-8")

        def fetcher(url):
            if "seed1" in url:
                return 200, html_no_jsonld, "text/html"
            return 200, json_seed_payload, "application/json"

        def empty_llm_transport(url, headers, payload, timeout, follow_redirects):
            return 200, {
                "model": payload["model"],
                "choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "stop"}],
                "usage": {},
            }

        client = ChatCompletionsClient(
            ApiConfig(),
            lambda: "mock-key",
            transport=empty_llm_transport,
            max_json_retries=0,
        )
        seed1 = SourceSeed("seed1_html", "Seed 1", "https://seed1.example/jobs", "html", max_pages=1, follow_detail_links=False)
        seed2 = SourceSeed("seed2_json", "Seed 2", "https://seed2.example/api", "json_api", max_pages=1)

        completed_events = []
        scout = DiscoveryScout(
            connectors=[HtmlPortalConnector(seed1), JsonApiConnector(seed2)],
            fetcher=fetcher,
            llm_client=client,
            model="claude-opus-5",
        )
        res = scout.run(
            is_first_run=True,
            first_day_target=50,
            on_source_complete=lambda s, cands, checked: completed_events.append((s["source_id"], len(cands))),
        )
        # Seed 1 empty LLM JSON must not crash Seed 2; Seed 2 still succeeds.
        self.assertEqual(res.new_verified_count, 1)
        self.assertEqual(res.candidates[0]["title"], "PhD AI4Science")
        self.assertEqual(completed_events, [("seed1_html", 0), ("seed2_json", 1)])

        # Resuming while skipping seed2_json keeps prior candidates without refetching seed2_json.
        resumed = scout.run(
            is_first_run=True,
            first_day_target=50,
            completed_source_ids=["seed1_html", "seed2_json"],
            initial_candidates=res.candidates,
            initial_sources_checked=res.sources_checked,
        )
        self.assertEqual(resumed.new_verified_count, 1)
        self.assertEqual(len(resumed.sources_checked), 2)

    def test_default_http_fetcher_handles_read_timeout_and_skips_pdf_links(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import time as _time

        class HangingBodyHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", "1000")
                self.end_headers()
                self.wfile.write(b"<html>partial")
                self.wfile.flush()
                _time.sleep(1.5)

            def log_message(self, fmt, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), HangingBodyHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            status, body, _ = default_http_fetcher(f"http://127.0.0.1:{port}/slow", timeout=1)
            self.assertEqual(status, 0)
            self.assertEqual(body, b"")
        finally:
            server.shutdown()
            server.server_close()

        # HtmlPortalConnector skips .pdf detail links and survives LLMTimeoutError on HTML pages.
        fetched_urls = []
        listing = b'<html><body><a href="/jobs/guide.pdf">PDF</a><a href="/jobs/real">Real</a></body></html>'
        real_detail = ("<html><body><main>" + ("PhD position details. " * 10) + "</main></body></html>").encode("utf-8")

        def fetcher(url):
            fetched_urls.append(url)
            if url.endswith("/jobs"):
                return 200, listing, "text/html"
            return 200, real_detail, "text/html"

        class TimeoutLLM:
            def complete_json(self, *, model, messages):
                raise LLMTimeoutError("timed out")

        conn = HtmlPortalConnector(SourceSeed("s", "S", "https://uni.example/jobs", "html", max_pages=1))
        items = conn.fetch_postings(fetcher=fetcher, llm_client=TimeoutLLM(), model="claude-opus-5")
        self.assertEqual(items, [])
        self.assertNotIn("https://uni.example/jobs/guide.pdf", fetched_urls)


class DashboardUiAlignmentTests(unittest.TestCase):
    def test_dashboard_exposes_low_match_logs_and_apply_links(self):
        repo_root = Path(__file__).resolve().parents[1]
        for js_name, expected in [
            ("state.js", "state.view==='low_match'"),
            ("ui.js", "Low_Match (0–15%)"),
            ("ui.js", "Mở link nộp hồ sơ"),
            ("agent.js", "Log tranh luận Writer–Reviewer"),
            ("agent.js", "Mở link nộp"),
        ]:
            content = (repo_root / "dashboard" / js_name).read_text(encoding="utf-8")
            self.assertIn(expected, content)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_or_refresh_workbook(
                out,
                [
                    {
                        "job_uid": "job_short_1",
                        "employer": "TU Delft",
                        "title": "PhD SciML",
                        "role_type": "PhD",
                        "country": "Netherlands",
                        "fit_score": 91,
                        "shortlisted": True,
                        "match_reason": "Strong match",
                        "application_method": "Portal",
                        "application_url": "https://apply.tudelft.example/1",
                        "source_url": "https://tudelft.example/1",
                        "package_status": "Đạt",
                        "review_rounds": 2,
                        "reviewer_verdict": "Accepted",
                        "package_dir": "applications/job_short_1",
                    },
                    {
                        "job_uid": "job_low_1",
                        "employer": "SalesCo",
                        "title": "Sales Rep",
                        "role_type": "Industry",
                        "country": "Germany",
                        "fit_score": 5,
                        "shortlisted": False,
                        "match_reason": "Unrelated",
                        "source_url": "https://sales.example/1",
                    },
                ],
                today=date(2026, 12, 6),
            )
            pkg_dir = out / "applications" / "job_short_1"
            pkg_dir.mkdir(parents=True)
            (pkg_dir / "cv.md").write_text("# CV", encoding="utf-8")
            (pkg_dir / "writer_reviewer_log.md").write_text("## Round 1\nDebate log", encoding="utf-8")
            (pkg_dir / "reviewer_verdict.json").write_text(
                json.dumps({"status": "Đạt", "rounds_completed": 2, "reviewer_verdict": "Accepted", "remaining_issues": []}),
                encoding="utf-8",
            )
            (pkg_dir / "submission_info.json").write_text(
                json.dumps({"application_method": "Portal", "application_url": "https://apply.tudelft.example/1"}),
                encoding="utf-8",
            )

            server = DashboardServer(repo_root, port=0, data_dir=out, mode="colab-dashboard")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{port}"})
                state_data = json.loads(conn.getresponse().read().decode("utf-8"))
                self.assertEqual(state_data["stats"]["shortlist"], 1)
                self.assertEqual(state_data["stats"]["low_match"], 1)
                self.assertEqual(state_data["stats"]["total"], 2)
                low_job = next(j for j in state_data["jobs"] if j["job_uid"] == "job_low_1")
                self.assertTrue(low_job["in_low_match"])

                conn.request("GET", "/api/agent", headers={"Host": f"127.0.0.1:{port}"})
                agent_data = json.loads(conn.getresponse().read().decode("utf-8"))
                pkg = agent_data["packages"]["job_short_1"]
                self.assertIn("Debate log", pkg["documents"]["review_log"])
                self.assertEqual(pkg["submission_info"]["application_url"], "https://apply.tudelft.example/1")
                self.assertIn("writer_reviewer_log.md", pkg["files"])
                conn.close()
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
