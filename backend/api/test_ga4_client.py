"""GA4 網站流量查詢：平台後台、廠商後台、ERP 文件的瀏覽不算進網站流量。"""
from datetime import date
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from api import ga4_client


class SiteTrafficFilterTest(SimpleTestCase):
    def test_site_traffic_excludes_backoffice_pages(self):
        client = MagicMock()
        client.run_report.return_value = MagicMock(rows=[])
        with patch.object(ga4_client, '_get_client', return_value=client), \
                patch.dict('os.environ', {'GA4_PROPERTY_ID': '123'}):
            result = ga4_client.get_site_traffic(date(2026, 10, 1), date(2026, 10, 3))

        self.assertEqual(len(result['daily']), 3)
        self.assertEqual(client.run_report.call_count, 2)
        for call in client.run_report.call_args_list:
            excluded = call.args[0].dimension_filter.not_expression.or_group.expressions
            self.assertEqual(
                [(e.filter.field_name, e.filter.string_filter.value) for e in excluded],
                [('pagePath', '/admin'), ('pagePath', '/vendor'), ('pagePath', '/developers')],
            )
