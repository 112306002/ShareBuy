"""風險等級的測試：不呼叫外部 API。"""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main

DANGER = {'word': '治療', 'label': 'x', 'severity': 'danger', 'group': 'g', 'law_ref': ''}
WARNING = {'word': '保證', 'label': 'x', 'severity': 'warning', 'group': 'g', 'law_ref': ''}
GRAY = {'phrase': '三天有感', 'label': 'x', 'reason': 'r', 'law_ref': '', 'severity': 'gray'}


class RiskLevelTests(unittest.TestCase):
    def test_nothing_found(self):
        self.assertEqual(main.get_risk_level([], []), 'none')

    def test_one_danger_is_high(self):
        self.assertEqual(main.get_risk_level([DANGER], []), 'high')

    def test_warning_is_medium_however_many(self):
        self.assertEqual(main.get_risk_level([WARNING] * 5, []), 'medium')

    def test_semantic_risk_is_medium(self):
        self.assertEqual(main.get_risk_level([], [], ['暗示療效']), 'medium')

    def test_gray_area_is_low_however_many(self):
        self.assertEqual(main.get_risk_level([], [GRAY] * 6), 'low')

    def test_medical_gray_area_is_high(self):
        self.assertEqual(main.get_risk_level([], [{**GRAY, 'medical': True}]), 'high')

    def test_worst_finding_wins(self):
        self.assertEqual(main.get_risk_level([DANGER, WARNING], [GRAY], ['x']), 'high')
        self.assertEqual(main.get_risk_level([WARNING], [GRAY]), 'medium')


class AnalyzeEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        item = patch.object(main, 'AI_CHECK_SHARED_SECRET', '')
        item.start()
        self.addCleanup(item.stop)

    def _analyze(self, text, semantic_risks=(), gray_areas=(), llm_error=None):
        ai = {
            'overall_assessment': '', 'semantic_risks': list(semantic_risks), 'suggestions': [],
            'compliant_alternatives': [], 'ai_enabled': True,
        }
        kwargs = {'side_effect': llm_error} if llm_error else {'return_value': (ai, list(gray_areas))}
        with patch.object(main, 'call_llm', **kwargs):
            response = self.client.post('/api/analyze', json={'text': text, 'category': 'food'})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_single_forbidden_word_is_high_even_with_high_score(self):
        data = self._analyze('這款食品可以治療感冒')
        self.assertEqual(data['risk_level'], 'high')
        self.assertGreaterEqual(data['score'], 80)

    def test_semantic_risk_changes_level_and_is_counted(self):
        data = self._analyze('喝了很有精神', semantic_risks=['暗示提升體力'])
        self.assertEqual(data['risk_level'], 'medium')
        self.assertEqual(data['semantic_count'], 1)

    def test_blank_semantic_risk_is_ignored(self):
        data = self._analyze('味道很好', semantic_risks=['', '  '])
        self.assertEqual(data['risk_level'], 'none')
        self.assertEqual(data['semantic_count'], 0)

    def test_medical_claim_in_food_is_high(self):
        data = self._analyze('喝了血糖都正常了', gray_areas=[{**GRAY, 'phrase': '血糖都正常了', 'medical': True}])
        self.assertEqual(data['risk_level'], 'high')
        self.assertTrue(data['gray_areas'][0]['medical'])

    def test_gray_only_is_low(self):
        data = self._analyze('三天有感喔', gray_areas=[GRAY])
        self.assertEqual(data['risk_level'], 'low')

    def test_ai_failure_still_uses_rules(self):
        data = self._analyze('這款食品可以治療感冒', llm_error=RuntimeError('503'))
        self.assertEqual(data['risk_level'], 'high')
        self.assertIsNone(data['ai_analysis'])

    def test_ai_failure_with_no_rule_findings_is_unverified_not_safe(self):
        data = self._analyze('喝了之後整個人都不一樣了', llm_error=RuntimeError('503'))
        self.assertEqual(data['risk_level'], 'unverified')

    def test_ai_failure_still_shows_rule_findings(self):
        self.assertEqual(self._analyze('這款食品可以治療感冒', llm_error=RuntimeError('503'))['risk_level'], 'high')

    def test_score_is_kept_for_old_clients(self):
        self.assertIn('score', self._analyze('味道很好'))
