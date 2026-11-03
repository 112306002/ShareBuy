from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0097_encrypt_bank_accounts'),
    ]

    operations = [
        migrations.RenameField(
            model_name='vendorpayoutbatch',
            old_name='destination_account_last4',
            new_name='destination_account_last5',
        ),
        migrations.AlterField(
            model_name='vendorpayoutbatch',
            name='destination_account_last5',
            field=models.CharField(blank=True, db_column='destination_account_last5', max_length=5, null=True),
        ),
    ]
