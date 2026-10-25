from django.db import migrations, models


class Migration(migrations.Migration):
    """只改選項的顯示名稱（「審核」→「確認」），資料庫裡存的值不變。"""

    dependencies = [
        ('api', '0083_kocmissionnew_end_reason_koc_returned'),
    ]

    operations = [
        migrations.AlterField(
            model_name='koc',
            name='approval_status',
            field=models.CharField(choices=[('pending', '待確認'), ('approved', '已通過'), ('rejected', '已拒絕')], db_column='approval_status', default='pending', max_length=50),
        ),
        migrations.AlterField(
            model_name='campaigns',
            name='review_mode',
            field=models.CharField(choices=[('vendor', '廠商確認'), ('platform', '平台自動加入')], db_column='review_mode', default='vendor', max_length=10),
        ),
        migrations.AlterField(
            model_name='vendor',
            name='status',
            field=models.CharField(choices=[('pending', '待確認'), ('approved', '已通過'), ('rejected', '已拒絕')], db_column='status', default='pending', max_length=20),
        ),
        migrations.AlterField(
            model_name='coupondisablerequest',
            name='status',
            field=models.CharField(choices=[('pending', '待確認'), ('approved', '已核准'), ('rejected', '已退回')], db_index=True, default='pending', max_length=20),
        ),
    ]
