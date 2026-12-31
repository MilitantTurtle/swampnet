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


class RatingsTests(unittest.TestCase):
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
                return SAMPLE_MD

            with mock.patch.object(ratings, "_get_json", fake_get):
                got = db.get(refresh=True)
            self.assertTrue(got["sources"]["openrouter"])
            self.assertTrue(got["sources"]["models_dev"])
            self.assertTrue(got["sources"]["free_llm"])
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


if __name__ == "__main__":
    unittest.main()
