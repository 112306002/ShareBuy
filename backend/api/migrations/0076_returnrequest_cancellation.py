from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0075_erp_api_keys'),
    ]

    operations = [
        migrations.AddField(
            model_name='returnrequest',
            name='cancelled_at',
            field=models.DateTimeField(blank=True, db_column='cancelled_at', null=True),
        ),
        migrations.AddField(
            model_name='returnrequest',
            name='cancelled_by',
            field=models.CharField(blank=True, choices=[('consumer', '消費者'), ('system', '系統（逾期未寄出）')], db_column='cancelled_by', max_length=10, null=True),
        ),
        migrations.AddField(
            model_name='returnrequest',
            name='cancel_reason',
            field=models.TextField(blank=True, db_column='cancel_reason', null=True),
        ),
    ]
