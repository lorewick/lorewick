"""Reasoning ("thinking") support: family detection by model id, the wire
parameter each family gets, the UI descriptor, and the build_payload hookup.

Detection is deliberately conservative: only recognized families get a
parameter — an unknown model must stay exactly as the server defaults it.
"""

import unittest

from server import llm, reasoning


class DetectTests(unittest.TestCase):
    def test_qwen_family_toggle(self):
        # the user's actual server id shape: provider prefix + quant suffix,
        # and underscore-joined fine-tune names (Gryphe_Qwen4)
        cap = reasoning.detect("unsloth/Qwen4-35B-A3B-GGUF")
        self.assertEqual(cap, {"kind": "toggle", "key": "enable_thinking"})
        for mid in (
            "Qwen/Qwen3-30B-A3B-Instruct-2507-Q4_K_M",
            "qwen3-8b",
            "QWQ-32B",
            "unsloth/Qwen4-35B-A3B-GGUF:Q8_0",
            "bartowski/Gryphe_Qwen4-35B-A3B-StyleTune-GGUF",
        ):
            self.assertEqual(reasoning.detect(mid)["kind"], "toggle", mid)
            self.assertEqual(reasoning.detect(mid)["key"], "enable_thinking", mid)

    def test_effort_families(self):
        for mid in ("o3", "openai/o3", "o4-mini", "o1-preview"):
            cap = reasoning.detect(mid)
            self.assertEqual(cap["kind"], "effort", mid)
            self.assertEqual(cap["levels"], ["low", "medium", "high"], mid)
        cap = reasoning.detect("gpt-oss-20b")
        self.assertEqual(cap, {"kind": "effort", "levels": ["low", "medium", "high"]})
        for mid in ("gpt-5", "openai/gpt-5.1", "gpt-6"):
            cap = reasoning.detect(mid)
            self.assertEqual(cap["kind"], "effort", mid)
            self.assertEqual(cap["levels"], ["minimal", "low", "medium", "high"], mid)

    def test_gemma4_toggle(self):
        for mid in (
            "culturerevolt/gemma-4-12b-heretic-abliterated-GGUF",
            "HauhauCS/Gemma4-26B-A4B-QAT-Uncensored-HauhauCS-Balanced-MTP",
            "google/gemma-4-27b-it",
            "gemma4:12b",
        ):
            cap = reasoning.detect(mid)
            self.assertEqual(cap, {"kind": "toggle", "key": "enable_thinking"}, mid)

    def test_deepseek_glm_toggle(self):
        for mid in (
            "deepseek-r1",
            "deepseek-ai/DeepSeek-V3-0324",
            "glm-z1-air",
            "glm-4.6",
            "zhipu/glm-4.5",
        ):
            cap = reasoning.detect(mid)
            self.assertEqual(cap, {"kind": "toggle", "key": "thinking"}, mid)

    def test_unknown_models_get_nothing(self):
        for mid in (
            "llama-3.3-70b",
            "mistral-small",
            "gemma-2-27b",
            "Qwen-2.5-72B",
            "qwen2.5-coder",
            "",
            None,
            "   ",
        ):
            self.assertIsNone(reasoning.detect(mid), repr(mid))

    def test_detection_is_case_insensitive(self):
        self.assertEqual(
            reasoning.detect("Unsloth/QWEN4-35B-A3B-GGUF")["kind"], "toggle"
        )
        self.assertEqual(reasoning.detect("OpenAI/GPT-5")["kind"], "effort")


class ApplyTests(unittest.TestCase):
    def test_effort_level_sent(self):
        payload = {}
        reasoning.apply_params(payload, {"model": "o3", "reasoning_effort": "high"})
        self.assertEqual(payload, {"reasoning_effort": "high"})

    def test_effort_level_outside_family_omitted(self):
        # o-series has no "minimal" — sending it would be an unknown param
        payload = {}
        reasoning.apply_params(payload, {"model": "o3", "reasoning_effort": "minimal"})
        self.assertEqual(payload, {})
        payload = {}
        reasoning.apply_params(
            payload, {"model": "gpt-5", "reasoning_effort": "minimal"}
        )
        self.assertEqual(payload, {"reasoning_effort": "minimal"})

    def test_effort_unset_omitted(self):
        for value in (None, "", "bogus"):
            payload = {}
            reasoning.apply_params(
                payload, {"model": "gpt-5", "reasoning_effort": value}
            )
            self.assertEqual(payload, {}, repr(value))

    def test_toggle_boolean_sent(self):
        payload = {}
        reasoning.apply_params(
            payload, {"model": "unsloth/Qwen4-35B-A3B-GGUF", "thinking": True}
        )
        self.assertEqual(payload, {"chat_template_kwargs": {"enable_thinking": True}})
        payload = {}
        reasoning.apply_params(payload, {"model": "deepseek-r1", "thinking": False})
        self.assertEqual(payload, {"chat_template_kwargs": {"thinking": False}})

    def test_toggle_unset_omitted(self):
        for value in (None, "yes", 1):
            payload = {}
            reasoning.apply_params(payload, {"model": "qwen3-8b", "thinking": value})
            self.assertEqual(payload, {}, repr(value))

    def test_unknown_model_never_gets_a_parameter(self):
        for cfg in (
            {"model": "llama-3.3-70b", "thinking": True},
            {"model": "llama-3.3-70b", "reasoning_effort": "high"},
            {"model": "", "thinking": True},
            {},
        ):
            payload = {}
            reasoning.apply_params(payload, cfg)
            self.assertEqual(payload, {}, str(cfg))

    def test_cross_family_field_ignored(self):
        # a toggle model must not receive reasoning_effort, and vice versa
        payload = {}
        reasoning.apply_params(
            payload, {"model": "qwen3-8b", "reasoning_effort": "high"}
        )
        self.assertEqual(payload, {})
        payload = {}
        reasoning.apply_params(payload, {"model": "o3", "thinking": True})
        self.assertEqual(payload, {})

    def test_none_cfg_is_safe(self):
        reasoning.apply_params({}, None)


class DescribeTests(unittest.TestCase):
    def test_toggle_descriptor(self):
        d = reasoning.describe({"model": "qwen3-8b", "thinking": True})
        self.assertEqual(d, {"kind": "toggle", "value": True})
        d = reasoning.describe({"model": "qwen3-8b", "thinking": None})
        self.assertEqual(d, {"kind": "toggle", "value": None})
        # a non-boolean stored value degrades to "not set"
        d = reasoning.describe({"model": "qwen3-8b", "thinking": "on"})
        self.assertEqual(d["value"], None)

    def test_effort_descriptor(self):
        d = reasoning.describe({"model": "gpt-5", "reasoning_effort": "high"})
        self.assertEqual(
            d,
            {
                "kind": "effort",
                "levels": ["minimal", "low", "medium", "high"],
                "value": "high",
            },
        )
        # a level the family does not support reads as "not set"
        d = reasoning.describe({"model": "o3", "reasoning_effort": "minimal"})
        self.assertEqual(d["value"], None)
        self.assertEqual(d["levels"], ["low", "medium", "high"])

    def test_model_override_for_unsaved_selection(self):
        d = reasoning.describe({"model": "qwen3-8b"}, model="gpt-5")
        self.assertEqual(d["kind"], "effort")
        self.assertIsNone(reasoning.describe({"model": "qwen3-8b"}, model="llama-x"))
        self.assertIsNone(reasoning.describe({}, model=None))
        self.assertIsNone(reasoning.describe({}, model=""))


class BuildPayloadIntegrationTests(unittest.TestCase):
    def test_payload_carries_reasoning_parameter(self):
        p = llm.build_payload(
            [], {"model": "unsloth/Qwen4-35B-A3B-GGUF", "thinking": True}, stream=False
        )
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": True})
        p = llm.build_payload(
            [],
            {
                "model": "culturerevolt/gemma-4-12b-heretic-abliterated-GGUF",
                "thinking": False,
            },
            stream=False,
        )
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        p = llm.build_payload(
            [], {"model": "gpt-5", "reasoning_effort": "low"}, stream=False
        )
        self.assertEqual(p["reasoning_effort"], "low")

    def test_payload_clean_for_unknown_model(self):
        p = llm.build_payload(
            [],
            {"model": "llama-3.3-70b", "thinking": True, "reasoning_effort": "high"},
            stream=False,
        )
        self.assertNotIn("chat_template_kwargs", p)
        self.assertNotIn("reasoning_effort", p)

    def test_unset_means_no_parameter(self):
        p = llm.build_payload([], {"model": "qwen3-8b", "thinking": None}, stream=False)
        self.assertNotIn("chat_template_kwargs", p)


if __name__ == "__main__":
    unittest.main()
