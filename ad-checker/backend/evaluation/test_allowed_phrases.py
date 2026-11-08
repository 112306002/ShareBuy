"""法規允許說法的過濾和 prompt 的測試。不呼叫外部 API。"""
import json
import unittest
from unittest.mock import patch

import main
from allowed_phrases import ALLOWED, is_allowed_phrase


class AllowedPhraseTests(unittest.TestCase):
    def test_official_phrases_and_intensified_versions_are_allowed(self):
        for phrase, category in [
            ('幫助維持消化道機能', 'food'), ('營養補給', 'food'), ('排便超順', 'food'), ('促進新陳代謝', 'food'),
            ('預防乾燥', 'cosmetic'), ('毛髮蓬鬆感很明顯', 'cosmetic'), ('髮絲蓬鬆', 'cosmetic'),
            ('使頭髮柔順富彈性', 'cosmetic'),
        ]:
            self.assertTrue(is_allowed_phrase(phrase, category), phrase)

    def test_real_violations_are_never_allowed(self):
        for phrase, category in [
            ('掉髮真的變少', 'cosmetic'), ('髮際線都長回來了', 'cosmetic'), ('活化毛囊', 'cosmetic'),
            ('擦三天痘痘全消', 'cosmetic'), ('斑直接淡掉', 'cosmetic'), ('血糖漂亮了', 'food'),
            ('三高都改善了', 'food'), ('肚子整個消下去', 'food'), ('增強免疫力', 'food'),
        ]:
            self.assertFalse(is_allowed_phrase(phrase, category), phrase)

    def test_allowed_list_is_per_category(self):
        # 淡化皺紋是化粧品可以說的，食品不行
        self.assertTrue(is_allowed_phrase('淡化皺紋', 'cosmetic'))
        self.assertFalse(is_allowed_phrase('淡化皺紋', 'food'))
        self.assertFalse(is_allowed_phrase('幫助消化', 'drug'))

    def test_too_short_fragment_is_not_matched(self):
        self.assertFalse(is_allowed_phrase('精神', 'food'))

    def test_food_list_matches_annex_one_count(self):
        self.assertEqual(len(ALLOWED['food']), 27)


class PromptTests(unittest.TestCase):
    def test_prompt_no_longer_demands_flagging(self):
        prompt = main.build_compliance_prompt('文案', [], 'food')
        self.assertNotIn('盡可能寬鬆', prompt)
        self.assertNotIn('通常不應為空陣列', prompt)
        self.assertIn('不要標為 gray_areas', prompt)
        self.assertIn('精神旺盛', prompt)

    def test_prompt_uses_category_specific_examples(self):
        self.assertIn('毛髮蓬鬆感', main.build_compliance_prompt('文案', [], 'cosmetic'))
        self.assertNotIn('毛髮蓬鬆感', main.build_compliance_prompt('文案', [], 'food'))


class FilterTests(unittest.TestCase):
    def _gray(self, text, category, phrases):
        raw = json.dumps({'gray_areas': [{'phrase': p, 'reason': 'r'} for p in phrases], 'semantic_risks': []}, ensure_ascii=False)
        with patch.object(main, 'GEMINI_API_KEY', 'fake'), patch.object(main, 'NGROK_ENDPOINT', ''), \
                patch.object(main, 'retrieve_similar_cases', return_value=[]), \
                patch.object(main, 'call_gemini', return_value=raw):
            _, gray_areas = main.call_llm(text, [], category, verify_alternatives=False)
        return [item['phrase'] for item in gray_areas]

    def test_allowed_phrase_flagged_by_model_is_removed(self):
        text = '洗完毛髮蓬鬆感很明顯，掉髮真的變少'
        self.assertEqual(self._gray(text, 'cosmetic', ['毛髮蓬鬆感很明顯', '掉髮真的變少']), ['掉髮真的變少'])

    def test_phrase_with_forbidden_word_is_kept_even_if_similar(self):
        word = next(group for group in main.detect_violations.__globals__['PROHIBITED_GROUPS'] if group['key'] == 'food_medical_efficacy')['words'][0]
        phrase = f'幫助消化{word}'
        self.assertEqual(self._gray(f'它可以{phrase}', 'food', [phrase]), [phrase])


class MedicalFlagTests(FilterTests):
    def _medical(self, category, flag):
        raw = json.dumps({'gray_areas': [{'phrase': '血糖都正常了', 'reason': 'r', 'medical': flag}], 'semantic_risks': []}, ensure_ascii=False)
        with patch.object(main, 'GEMINI_API_KEY', 'fake'), patch.object(main, 'NGROK_ENDPOINT', ''), \
                patch.object(main, 'retrieve_similar_cases', return_value=[]), \
                patch.object(main, 'call_gemini', return_value=raw):
            _, gray_areas = main.call_llm('喝了血糖都正常了', [], category, verify_alternatives=False)
        return gray_areas[0]['medical']

    def test_medical_flag_kept_for_food_and_cosmetic(self):
        self.assertTrue(self._medical('food', True))
        self.assertTrue(self._medical('cosmetic', True))

    def test_drug_and_device_can_claim_efficacy(self):
        self.assertFalse(self._medical('drug', True))
        self.assertFalse(self._medical('medical_device', True))

    def test_only_explicit_true_counts(self):
        self.assertFalse(self._medical('food', 'true'))
        self.assertFalse(self._medical('food', False))

