"""「其他」類（一般商品）的規則比對：一樣不能宣傳醫療效能（藥事法第69條），不靠 AI 也要抓得到。"""
import unittest

from rules import detect_violations


def words(text, category='other'):
    return {v['word'] for v in detect_violations(text, category)}


class OtherCategoryMedicalTests(unittest.TestCase):
    def test_medical_claims_are_danger(self):
        found = detect_violations('穿上這件衣服可以預防癌症，還能根治糖尿病、降血壓', 'other')
        self.assertTrue({'預防癌症', '根治', '降血壓'} <= {v['word'] for v in found})
        for violation in found:
            self.assertEqual(violation['severity'], 'danger')
            self.assertIn('藥事法第69條', violation['law_ref'])

    def test_plain_disease_name_and_everyday_words_not_flagged(self):
        self.assertEqual(words('糖尿病友的飲食指南，療癒系插畫'), set())
        self.assertEqual(words('洗碗精添加抗菌配方，殺菌力強'), set())

    def test_rule_only_applies_to_other(self):
        groups = {v['group'] for v in detect_violations('可以治療感冒', 'medical_device')}
        self.assertNotIn('general_medical_efficacy', groups)

    def test_exaggeration_has_law_ref_for_other(self):
        found = [v for v in detect_violations('保證有效', 'other') if v['word'] == '保證']
        self.assertIn('公平交易法第21條', found[0]['law_ref'])


if __name__ == '__main__':
    unittest.main()
