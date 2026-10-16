import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0069_merge_admin_security_and_commission'),
    ]

    operations = [
        migrations.CreateModel(
            name='PayoutSignature',
            fields=[
                ('signature_id', models.AutoField(primary_key=True, serialize=False)),
                ('signer_name', models.CharField(max_length=200)),
                ('signer_email', models.EmailField(max_length=255)),
                ('signer_role', models.CharField(max_length=50)),
                ('payout_type', models.CharField(choices=[('vendor_payout_batch', '廠商貨款月結'), ('koc_payout', 'KOC 分潤撥款')], max_length=30)),
                ('payout_ref_id', models.CharField(max_length=50)),
                ('action', models.CharField(max_length=20)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=14)),
                ('payee_name', models.CharField(blank=True, default='', max_length=200)),
                ('payload', models.JSONField()),
                ('statement', models.TextField()),
                ('signature_image_key', models.CharField(max_length=255)),
                ('signature_image_sha256', models.CharField(max_length=64)),
                ('auth_method', models.CharField(default='password', max_length=30)),
                ('ip_address', models.CharField(blank=True, default='', max_length=50)),
                ('user_agent', models.CharField(blank=True, default='', max_length=255)),
                ('signed_at', models.DateTimeField()),
                ('record_hash', models.CharField(max_length=64)),
                ('admin', models.ForeignKey(db_column='admin_id', on_delete=django.db.models.deletion.PROTECT, related_name='payout_signatures', to='api.admins')),
            ],
            options={
                'db_table': 'Payout_Signature',
                'ordering': ['-signed_at'],
                'indexes': [models.Index(fields=['payout_type', 'payout_ref_id'], name='idx_psig_payout')],
            },
        ),
    ]
