import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import ratings  # noqa: E402


SAMPLE_OR = {
    "data": [
        {
            "id": "anthropic/claude-opus-5.6",
            "context_length": 200000,
            "pricing": {"prompt": "0.000005", "completion": "0.000025"},
            "benchmarks": {"artificial_analysis": {"intelligence_index": 65, "coding_agent_index": 60, "engineering_index": 70}},
        },
        {
            "id": "z-ai/glm-5.3:free",
            "context_length": 1048576,
            "pricing": {"prompt": "0", "completion": "0"},
            "benchmarks": {"artificial_analysis": {"intelligence_index": None, "coding_agent_index": 40, "engineering_index": 34}},
        },
        {
            "id": "z-ai/glm-5.3-flash",
            "context_length": 1048576,
            "pricing": {"prompt": "0.000000075", "completion": "0.00000025"},
            "benchmarks": {"artificial_analysis": {"intelligence_index": 26, "coding_agent_index": 37, "engineering_index": 32}},
        },
        {
            "id": "z-ai/glm-5.4",
            "context_length": 1048576,
            "pricing": {"prompt": "0.0000014", "completion": "0.0000044"},
            "benchmarks": {"artificial_analysis": {"intelligence_index": 37, "coding_agent_index": None, "engineering_index": 43}},
        },
        {
            "id": "z-ai/glm-4.7-flash",
            "context_length": 131072,
            "pricing": {"prompt": "0.00000006", "completion": "0.0000004"},
            "benchmarks": {"artificial_analysis": {"intelligence_index": None, "coding_agent_index": None, "engineering_index": None}},
        },
    ]
}

SAMPLE_MD = {
    "zai": {
        "models": {
            "glm-4.5-flash": {"cost": {"input": 0, "output": 0}, "limit": {"context": 131072}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text"]}},
            "glm-4.6v-flash": {"cost": {"input": 0, "output": 0}, "limit": {"context": 131072}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text", "image"]}},
            "glm-4.7-flash": {"cost": {"input": 0, "output": 0}, "limit": {"context": 202752}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text"]}},
            "glm-4.7-flashx": {"cost": {"input": 0.07, "output": 0.4}, "limit": {"context": 202752}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text"]}},
            "glm-5.3-flash": {"cost": {"input": 0.15, "output": 0.5}, "limit": {"context": 1000000}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text", "image"]}},
        }
    },
    "zai-coding-plan": {
        "models": {
            "glm-5.3": {"cost": {"input": 0, "output": 0}, "limit": {"context": 1000000}, "reasoning": True, "tool_call": True, "modalities": {"input": ["text"]}},
        }
    },
}


SAMPLE_FL = {
    "updated_at": "2026-12-31",
    "provider_count": 2,
    "model_count": 3,
    "providers": [
        {
            "slug": "z-ai",
            "name": "Z.AI (GLM)",
            "category": "permanent",
            "signup_requirement": "registration",
            "rate_limit": "~1 request/second",
            "daily_limit": "~1,000 requests/day",
            "openai_base_url": "https://api.z.ai/api/paas/v4",
            "key_help_url": "https://free-llm.com/provider/z-ai",
            "website": "https://z.ai/",
            "verified": False,
            "models": [
                {"id": "glm-4.7-flash", "name": "GLM-4.7-Flash", "key": "glm-4.7-flash", "kind": "chat", "vision": False, "context_tokens": 200000},
                {"id": "whisper-x", "name": "Whisper", "key": "whisper", "kind": "audio", "vision": False, "context_tokens": 0},
            ],
        },
        {
            "slug": "groq-cloud",
            "name": "Groq",
            "category": "permanent",
            "signup_requirement": "no",
            "rate_limit": "10 RPM",
            "daily_limit": "100 RPD",
            "models": [{"id": "openai/gpt-oss-120b", "name": "GPT-OSS 120B", "key": "gpt-oss-120b", "kind": "chat", "vision": False, "context_tokens": 131000}],
        },
    ],
}

SAMPLE_STATUS = {
    "checked_at": "2026-12-31 03:32:52",
    "providers": [
        {"slug": "z-ai", "history": {"2026-12-30": "down", "2026-12-31": "ok"}},
        {"slug": "groq-cloud", "history": {"2026-12-31": "down"}},
    ],
}


SAMPLE_SWE = {
    "leaderboards": [
        {
            "name": "Verified",
            "results": [
                {"resolved": 72.8, "tags": ["Model: glm-5", "System: Attempts - 1"]},
                {"resolved": 55.4, "tags": ["Model: glm-4.6"]},
                {"resolved": 68.2, "tags": ["Model: https://huggingface.co/zai-org/GLM-4.6"]},
                {"resolved": 99.0, "tags": ["Model: glm-5", "Model: claude-4-sonnet"]},  # ensemble, must skip
            ],
        },
        {
            "name": "Lite",
            "results": [
                {"resolved": 65.33, "tags": ["Model: glm-5.3-flash"]},
                {"resolved": 90.0, "tags": ["Model: glm-5"]},  # Verified must win over Lite
            ],
        },
    ]
}


class RatingsTests(unittest.TestCase):
    def test_parse_aa_free_extracts_efforts_and_speed(self):
        pages = [
            {
                "tier": "free",
                "intelligence_index_version": "v5.1.1",
                "data": [
                    {
                        "name": "Gemini 4 Neon (Extra High)",
                        "slug": "gemini-4-neon-xhigh",
                        "evaluations": {"artificial_analysis_intelligence_index": 61.2, "artificial_analysis_coding_index": 59.0, "artificial_analysis_agentic_index": None},
                        "pricing": {"price_1m_input_tokens": 3.0, "price_1m_output_tokens": 15.0},
                        "performance": {"median_output_tokens_per_second": 110.4},
                    },
                    {
                        "name": "Gemini 4 Neon (Medium Effort)",
                        "slug": "gemini-4-neon-medium",
                        "evaluations": {"artificial_analysis_intelligence_index": 51.0, "artificial_analysis_coding_index": None, "artificial_analysis_agentic_index": None},
                        "pricing": {"price_1m_input_tokens": 3.0, "price_1m_output_tokens": 15.0},
                        "performance": {"median_output_tokens_per_second": 115.2},
                    },
                    {
                        "name": "Unscored Model",
                        "slug": "unscored",
                        "evaluations": {"artificial_analysis_intelligence_index": None, "artificial_analysis_coding_index": None, "artificial_analysis_agentic_index": None},
                    },
                ],
            }
        ]
        models, ver = ratings.parse_aa_free(pages)
        self.assertEqual(ver, "v5.1.1")
        self.assertEqual(len(models), 2)
        self.assertEqual((models[0]["key"], models[0]["effort"], models[0]["score"], models[0]["coding_score"], models[0]["tok_s"]),
                         ("gemini4neon", "xhigh", 61.2, 59.0, 110))
        self.assertEqual((models[1]["key"], models[1]["effort"], models[1]["score"], models[1]["tok_s"]),
                         ("gemini4neon", "medium", 51.0, 115))
        extra_pages = [{
            "intelligence_index_version": "5.1",
            "data": [
                {"slug": "claude-opus-5-6-xhigh", "name": "Claude Opus 5.6 (Xhigh, Default Fallback)", "evaluations": {"artificial_analysis_intelligence_index": 62.0}},
                {"slug": "deepseek-v4-1-flash-1214-nr", "name": "DeepSeek V4.1 Flash 1214 (Non-reasoning)", "evaluations": {"artificial_analysis_intelligence_index": 25.0}},
                {"slug": "gpt-6-3-astra-p", "name": "GPT-6.3 Astra (Persistent)", "evaluations": {"artificial_analysis_intelligence_index": 61.0}},
                {"slug": "command-a-plus", "name": "Command A+", "evaluations": {"artificial_analysis_intelligence_index": 6.0}},
                {"slug": "ling-3-3-flash", "name": "Ling 3.3 Flash", "evaluations": {"artificial_analysis_intelligence_index": 41.0}},
            ],
        }]
        extra, ver2 = ratings.parse_aa_free(extra_pages)
        self.assertEqual(ver2, "5.1")
        got = {x["slug"]: (x["key"], x["effort"], x["score"]) for x in extra}
        self.assertEqual(got["claude-opus-5-6-xhigh"], ("claudeopus56", "xhigh", 62.0))
        self.assertEqual(got["deepseek-v4-1-flash-1214-nr"], ("deepseekv41flash1214", "none", 25.0))
        self.assertEqual(got["gpt-6-3-astra-p"], ("gpt63astra", "", 61.0))
        self.assertEqual(got["command-a-plus"], ("commandaplus", "", 6.0))
        self.assertNotEqual(ratings.swe_norm("Command A+"), ratings.swe_norm("Command A"))
        # Legacy cached aa_models with un-normalized keys are repaired on _load() and backfill missing scores.
        with tempfile.TemporaryDirectory() as tmp:
            import json
            raw_cache = {
                "fetched_at": 1, "best_score": 65, "best_coding": 60, "scores": {}, "providers": {},
                "aa_models": [{"slug": "claude-opus-5-6-xhigh", "key": "claudeopus56xhighdefaultfallback", "name": "Claude Opus 5.6 (Xhigh, Default Fallback)", "effort": "", "score": 62.0},
                              {"slug": "ling-3-3-flash", "key": "ling33flash", "name": "Ling 3.3 Flash", "effort": "", "score": 41.0}],
            }
            with open(os.path.join(tmp, "model_ratings.json"), "w", encoding="utf-8") as f:
                json.dump(raw_cache, f)
            reloaded = ratings.ModelRatings(tmp)
            self.assertEqual((reloaded.data["aa_models"][0]["key"], reloaded.data["aa_models"][0]["effort"]), ("claudeopus56", "xhigh"))
            self.assertEqual(reloaded.summary_for("inclusionai/ling-3.3-flash"), "intel 41")
            self.assertGreater(reloaded.rank_score("inclusionai/ling-3.3-flash"), 0)

    def test_parse_swe_bench_skips_ensembles_prefers_verified_and_marks_self_reported(self):
        got = ratings.parse_swe_bench(SAMPLE_SWE)
        self.assertEqual(got["glm5"], {"resolved": 72.8, "board": "verified", "self_reported": False, "label": "glm-5"})
        self.assertEqual(got["glm46"]["resolved"], 68.2)
        self.assertEqual(got["glm53flash"], {"resolved": 65.3, "board": "lite", "self_reported": False, "label": "glm-5.3-flash"})
        self.assertTrue(got["glm47flash"]["self_reported"])
        self.assertEqual((got["gemini38flash"]["board"], got["gemini38flash"]["self_reported"]), ("deepswe", True))      # with where it was read
        self.assertTrue(got["gemini38flash"]["source"].startswith("https://deepmind.google/"))
        self.assertEqual(got["glm47flash"]["resolved"], 59.2)
        self.assertEqual(ratings.swe_norm("accounts/fireworks/models/deepseek-v4p1-flash"), "deepseekv41flash")
        self.assertEqual(ratings.swe_norm("accounts/fireworks/models/glm-5p3-flash"), "glm53flash")

    def test_parse_free_llm_merges_status_and_filters_chat_models(self):
        provs, meta = ratings.parse_free_llm(SAMPLE_FL, SAMPLE_STATUS)
        self.assertEqual(meta["source"], "https://free-llm.com")
        self.assertEqual(provs["z-ai"]["status"], "ok")
        self.assertEqual([m["id"] for m in provs["z-ai"]["models"]], ["glm-4.7-flash"])
        self.assertEqual(provs["groq-cloud"]["status"], "down")
        self.assertEqual(provs["groq-cloud"]["signup"], "no")

    def test_parse_openrouter_keeps_coding_and_intel_scores(self):
        scores, best_s, best_c = ratings.parse_openrouter(SAMPLE_OR["data"])
        self.assertEqual((best_s, best_c), (65.0, 60.0))
        self.assertEqual(scores["z-ai/glm-5.3"]["coding_score"], 40)
        self.assertEqual(scores["z-ai/glm-5.3"]["strength"], 4)          # 40 >= 60 * 0.55 (33)
        self.assertEqual(scores["z-ai/glm-5.3-flash"]["score"], 26)
        self.assertEqual(scores["z-ai/glm-5.3-flash"]["coding_score"], 37)
        self.assertEqual(scores["z-ai/glm-5.3-flash"]["strength"], 3)    # 26 >= 65 * 0.35 (22.75)
        self.assertEqual(scores["anthropic/claude-opus-5.6"]["strength"], 6)
        self.assertEqual(scores["z-ai/glm-5.4"]["score"], 37)
        self.assertEqual(scores["z-ai/glm-5.4"]["engineering_score"], 43)
        self.assertNotIn("z-ai/glm-4.7-flash", scores)

    def test_parse_models_dev_distinguishes_free_paid_and_subscription(self):
        provs = ratings.parse_models_dev(SAMPLE_MD)
        self.assertTrue(provs["zai"]["glm-4.5-flash"]["free"])
        self.assertTrue(provs["zai"]["glm-4.6v-flash"]["free"])
        self.assertTrue(provs["zai"]["glm-4.6v-flash"]["vision"])
        self.assertTrue(provs["zai"]["glm-4.7-flash"]["free"])
        self.assertFalse(provs["zai"]["glm-4.7-flashx"]["free"])
        self.assertFalse(provs["zai"]["glm-5.3-flash"]["free"])
        self.assertFalse(provs["zai-coding-plan"]["glm-5.3"]["free"])
        self.assertTrue(provs["zai-coding-plan"]["glm-5.3"]["subscription"])

    def test_cache_persists_and_falls_back_when_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = ratings.ModelRatings(tmp)
            # Before any fetch, fallback knows the 3 free Z.AI models
            self.assertTrue(db.data["providers"]["zai"]["glm-4.7-flash"]["free"])
            self.assertNotIn("glm-4.7-flashx", db.data["providers"]["zai"])

            def fake_get(url, timeout=20):
                if "openrouter" in url:
                    return SAMPLE_OR
                if "status.json" in url:
                    return SAMPLE_STATUS
                if "catalog.json" in url:
                    return SAMPLE_FL
                if "leaderboards.json" in url:
                    return SAMPLE_SWE
                return SAMPLE_MD

            with mock.patch.object(ratings, "_get_json", fake_get):
                got = db.get(refresh=True)
            self.assertTrue(got["sources"]["openrouter"])
            self.assertTrue(got["sources"]["models_dev"])
            self.assertTrue(got["sources"]["free_llm"])
            self.assertTrue(got["sources"]["swe_bench"])
            self.assertEqual(got["swe_scores"]["glm5"]["resolved"], 72.8)
            self.assertEqual(got["free_llm"]["z-ai"]["status"], "ok")
            self.assertTrue(os.path.exists(db.path))

            # Reload from disk without network
            reloaded = ratings.ModelRatings(tmp)
            self.assertEqual(reloaded.data["scores"]["z-ai/glm-5.3"]["coding_score"], 40)
            self.assertFalse(reloaded.data["providers"]["zai"]["glm-4.7-flashx"]["free"])

            # If a refresh fails, keep the cached good data
            with mock.patch.object(ratings, "_get_json", side_effect=OSError("offline")):
                after = reloaded.get(refresh=True)
            self.assertEqual(after["scores"]["z-ai/glm-5.3"]["coding_score"], 40)
            self.assertEqual(reloaded.summary_for("openrouter/z-ai/glm-5.3-flash:free"), "coding 37, intel 26, SWE Lite 65.3%")
            self.assertEqual(reloaded.summary_for("zai/glm-4.7-flash"), "SWE 59.2% self-reported")
            self.assertEqual(reloaded.summary_for("zai/glm-5.2"), "SWE Pro 62.1% self-reported")
            self.assertEqual(reloaded.summary_for("openrouter/prime-intellect/intellect-4:free"), "TB 2.1 81.0% self-reported")
            self.assertEqual(reloaded.summary_for("openrouter/google/gemma-4-31b-it:free"), "LCB v6 80.0% self-reported")
            self.assertEqual(reloaded.data["scores"]["z-ai/glm-5.3"]["swamp_avg"], 55)
            self.assertTrue(reloaded.data["scores"]["z-ai/glm-5.3"]["swamp_est"])
            self.assertAlmostEqual(reloaded.data["scores"]["z-ai/glm-5.3"]["est_score"], 28.3, places=1)
            self.assertFalse(reloaded.data["scores"]["z-ai/glm-5.3-flash"]["swamp_est"])
            self.assertEqual(reloaded.rank_score("z-ai/glm-5.3"), 55.0)
            self.assertEqual(reloaded.summary_for("unknown/model-x"), "")


if __name__ == "__main__":
    unittest.main()
