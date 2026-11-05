"""Gemini 換模型、冷卻和時間上限的測試。用假的模型和時鐘，不會呼叫外部 API。"""
import json
import time
import unittest
from unittest.mock import patch

import numpy as np

import main


class ResourceExhausted(Exception):
    pass


class ServiceUnavailable(Exception):
    pass


class DeadlineExceeded(Exception):
    pass


class NotFound(Exception):
    pass


MODELS = [('big', 30), ('mid', 15), ('lite', 15)]


class FakeResponse:
    text = '{"ok": true}'


class GeminiFallbackTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.failures = {}
        self.now = 1000.0
        test = self

        class FakeModel:
            def __init__(self, name):
                self.name = name

            def generate_content(self, prompt, generation_config, request_options):
                test.calls.append((self.name, request_options['timeout']))
                self.assert_no_sdk_retry(request_options)
                error = test.failures.get(self.name)
                if error:
                    raise error
                return FakeResponse()

            @staticmethod
            def assert_no_sdk_retry(request_options):
                test.assertIsNone(request_options['retry'])

        patches = [
            patch.object(main, 'GEMINI_API_KEY', 'fake'),
            patch.object(main, 'GEMINI_MODELS', MODELS),
            patch.object(main, '_gemini_blocked_until', {}),
            patch.object(main.genai, 'GenerativeModel', FakeModel),
            patch.object(main.time, 'monotonic', lambda: self.now),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def _names(self):
        return [name for name, _ in self.calls]

    def test_uses_first_model_when_healthy(self):
        self.assertEqual(main.call_gemini('p'), FakeResponse.text)
        self.assertEqual(self._names(), ['big'])

    def test_falls_back_to_next_model(self):
        self.failures['big'] = ServiceUnavailable()
        main.call_gemini('p')
        self.assertEqual(self._names(), ['big', 'mid'])

    def test_failed_model_is_skipped_on_next_call(self):
        self.failures['big'] = ResourceExhausted()
        main.call_gemini('p')
        self.calls.clear()
        main.call_gemini('p')
        self.assertEqual(self._names(), ['mid'])

    def test_model_is_tried_again_after_cooldown(self):
        self.failures['big'] = ServiceUnavailable()
        main.call_gemini('p')
        self.failures.clear()
        self.calls.clear()
        self.now += main.GEMINI_COOLDOWN_SECONDS['ServiceUnavailable'] + 1
        main.call_gemini('p')
        self.assertEqual(self._names(), ['big'])

    def test_quota_error_cools_down_longer_than_busy_error(self):
        self.failures['big'] = ResourceExhausted()
        main.call_gemini('p')
        self.calls.clear()
        self.now += main.GEMINI_COOLDOWN_SECONDS['ServiceUnavailable'] + 1
        self.failures.clear()
        main.call_gemini('p')
        self.assertEqual(self._names(), ['mid'])

    def test_all_models_failed_raises_last_error(self):
        self.failures.update(big=NotFound(), mid=ServiceUnavailable(), lite=DeadlineExceeded())
        with self.assertRaises(DeadlineExceeded):
            main.call_gemini('p')
        self.assertEqual(len(self.calls), 3)

    def test_when_all_cooling_still_tries_last_model(self):
        self.failures.update(big=NotFound(), mid=NotFound(), lite=ServiceUnavailable())
        with self.assertRaises(ServiceUnavailable):
            main.call_gemini('p')
        self.failures.clear()
        self.calls.clear()
        self.assertEqual(main.call_gemini('p'), FakeResponse.text)
        self.assertEqual(self._names(), ['lite'])

    def test_total_budget_limits_each_timeout_and_stops_trying(self):

        with patch.object(main, 'GEMINI_MODELS', [('a', 100), ('b', 100), ('c', 100)]):
            original = main.genai.GenerativeModel
            test = self

            class Clocked(original):
                def generate_content(self, prompt, generation_config, request_options):
                    test.calls.append((self.name, request_options['timeout']))
                    test.now += 58
                    raise DeadlineExceeded()

            with patch.object(main.genai, 'GenerativeModel', Clocked):
                with self.assertRaises(DeadlineExceeded):
                    main.call_gemini('p')
        self.assertEqual(self.calls[0][1], main.GEMINI_TOTAL_BUDGET_SECONDS)
        self.assertEqual(len(self.calls), 1)

    def test_no_api_key_returns_none(self):
        with patch.object(main, 'GEMINI_API_KEY', ''):
            self.assertIsNone(main.call_gemini('p'))


class ModelOutputTests(unittest.TestCase):
    def test_line_break_inside_json_string_is_accepted(self):
        # 輕量模型會在字串裡直接換行，以前會解析失敗，整次退回只用規則
        raw = '{"overall_assessment": "第一行\n第二行", "gray_areas": [], "semantic_risks": [], "suggestions": []}'
        with patch.object(main, 'GEMINI_API_KEY', 'fake'), patch.object(main, 'NGROK_ENDPOINT', ''), \
                patch.object(main, 'retrieve_similar_cases', return_value=[]), \
                patch.object(main, 'call_gemini', return_value=raw):
            ai_result, gray_areas = main.call_llm('文案', [], 'food')
        self.assertEqual(ai_result['overall_assessment'], '第一行\n第二行')
        self.assertEqual(gray_areas, [])


class AlternativeVerificationTests(unittest.TestCase):
    """建議的替代句不能自己都過不了檢測"""

    def _analyze(self, alternatives, flagged=(), semantic=(), failing=()):
        def fake_model(prompt):
            if '【待審文案】\n原文' in prompt:
                return json.dumps({'gray_areas': [], 'semantic_risks': [], 'compliant_alternatives': alternatives}, ensure_ascii=False)
            for item in failing:
                if f'【待審文案】\n{item}' in prompt:
                    raise RuntimeError('503')
            gray = [{'phrase': item} for item in flagged if f'【待審文案】\n{item}' in prompt]
            risks = ['有風險' for item in semantic if f'【待審文案】\n{item}' in prompt]
            return json.dumps({'gray_areas': gray, 'semantic_risks': risks}, ensure_ascii=False)

        with patch.object(main, 'GEMINI_API_KEY', 'fake'), patch.object(main, 'NGROK_ENDPOINT', ''), \
                patch.object(main, 'retrieve_similar_cases', return_value=[]), \
                patch.object(main, 'call_gemini', side_effect=fake_model) as model:
            ai_result, _ = main.call_llm('原文', [], 'food')
        return ai_result['compliant_alternatives'], model

    def test_passing_alternative_is_kept(self):
        kept, model = self._analyze(['味道清爽好入口'])
        self.assertEqual(kept, ['味道清爽好入口'])
        self.assertEqual(model.call_count, 2)

    def test_alternative_flagged_as_gray_is_removed(self):
        kept, _ = self._analyze(['味道清爽', '氣色變好'], flagged=['氣色變好'])
        self.assertEqual(kept, ['味道清爽'])

    def test_alternative_with_semantic_risk_is_removed(self):
        kept, _ = self._analyze(['味道清爽', '喝了很有精神'], semantic=['喝了很有精神'])
        self.assertEqual(kept, ['味道清爽'])

    def test_alternative_with_rule_violation_is_removed_without_calling_model(self):
        word = next(group for group in main.detect_violations.__globals__['PROHIBITED_GROUPS'] if group['key'] == 'food_medical_efficacy')['words'][0]
        kept, model = self._analyze([f'可以{word}'])
        self.assertEqual(kept, [])
        self.assertEqual(model.call_count, 1)

    def test_failed_check_does_not_show_unverified_alternative(self):
        kept, _ = self._analyze(['味道清爽'], failing=['味道清爽'])
        self.assertEqual(kept, [])

    def test_only_checks_limited_number_to_keep_cost_down(self):
        kept, model = self._analyze([f'句子{i}' for i in range(6)])
        self.assertEqual(len(kept), main.MAX_ALTERNATIVES_TO_CHECK)
        self.assertEqual(model.call_count, main.MAX_ALTERNATIVES_TO_CHECK + 1)


class TemperatureTests(GeminiFallbackTests):
    def test_uses_temperature_zero_for_consistency(self):
        seen = {}

        class Recording:
            def __init__(self, name):
                pass

            def generate_content(self, prompt, generation_config, request_options):
                seen.update(generation_config)
                return FakeResponse()

        with patch.object(main.genai, 'GenerativeModel', Recording):
            main.call_gemini('p')
        self.assertEqual(seen['temperature'], 0)


class ConfigTests(unittest.TestCase):
    def test_parse_models(self):
        self.assertEqual(main._parse_gemini_models('a:10, b:20'), [('a', 10), ('b', 20)])

    def test_invalid_timeout_uses_default(self):
        self.assertEqual(main._parse_gemini_models('a'), [('a', 30)])


class RetrievalSpeedTests(unittest.TestCase):
    def setUp(self):
        patches = [
            patch.object(main, 'GEMINI_API_KEY', 'fake'),
            patch.object(main, '_case_bank', [{'id': 'A'}, {'id': 'B'}]),
            patch.object(main, '_case_categories', ['food', 'food']),
            patch.object(main, '_case_vectors', np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_clauses_are_embedded_in_parallel(self):
        def slow_embed(text):
            time.sleep(0.2)
            return np.array([1.0, 0.0], dtype=np.float32)

        text = '，'.join(f'這是第{i}句文案內容' for i in range(8))
        with patch.object(main, '_embed_query', side_effect=slow_embed):
            started = time.perf_counter()
            result = main.retrieve_similar_cases(text, 'food')
        self.assertLess(time.perf_counter() - started, 0.8)
        self.assertEqual(result[0]['id'], 'A')

    def test_one_failed_clause_does_not_drop_others(self):
        def embed(text):
            if '壞' in text:
                raise RuntimeError('503')
            return np.array([0.0, 1.0], dtype=np.float32)

        with patch.object(main, '_embed_query', side_effect=embed):
            result = main.retrieve_similar_cases('這一句會壞掉喔，這一句是正常的', 'food')
        self.assertEqual(result[0]['id'], 'B')
