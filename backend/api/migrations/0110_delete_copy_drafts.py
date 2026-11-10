# 文案草稿改成只存在 KOC 的瀏覽器分頁（sessionStorage），不再存進資料庫；
# 刪掉之前存下的草稿。無法復原，所以反向遷移什麼都不做。
from django.db import migrations


def delete_drafts(apps, schema_editor):
    apps.get_model('api', 'Submissions').objects.filter(status='draft').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0109_promo_code_format'),
    ]

    operations = [
        migrations.RunPython(delete_drafts, migrations.RunPython.noop),
    ]
