from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0082_merge_20261019_review_mode'),
    ]

    operations = [
        migrations.AlterField(
            model_name='kocmissionnew',
            name='end_reason',
            field=models.CharField(blank=True, choices=[('expired', '已過期'), ('cancelled', 'KOC取消'), ('admin_closed', '平台終止'), ('koc_returned', 'KOC退貨終止')], db_column='end_reason', max_length=20, null=True),
        ),
    ]
