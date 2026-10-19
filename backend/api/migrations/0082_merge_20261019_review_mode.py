# 合併兩條同時從 0080 長出來的 migration：
# 0081_merge_20261019_2242（優惠碼停用申請那邊的合併）與 0081_campaigns_review_mode（活動審核方式）

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0081_campaigns_review_mode'),
        ('api', '0081_merge_20261019_2242'),
    ]

    operations = [
    ]
