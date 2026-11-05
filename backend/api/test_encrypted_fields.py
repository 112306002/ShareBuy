from io import StringIO

from cryptography.fernet import Fernet
from django.core.exceptions import FieldError, ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from api.encrypted_fields import ENCRYPTED_COLUMN_LENGTH, ENCRYPTED_PREFIX, FieldDecryptError, encrypt_value
from api.models import KOC, Payouts, RemunerationForm, User, Vendor
from api.serializers import UpdateKOCProfileSerializer

ACCOUNT = '00123456789012'


def _raw(koc):
    with connection.cursor() as cursor:
        cursor.execute('SELECT bank_account FROM Koc WHERE koc_id = %s', [koc.pk])
        return cursor.fetchone()[0]


def _set_raw(koc, value):
    with connection.cursor() as cursor:
        cursor.execute('UPDATE Koc SET bank_account = %s WHERE koc_id = %s', [value, koc.pk])


def _run_command(*args):
    out = StringIO()
    call_command('encrypt_bank_accounts', *args, stdout=out)
    return out.getvalue()


class EncryptedFieldBase(TestCase):
    def setUp(self):
        user = User.objects.create(user_id='U_ENC', role='koc', name='測試')
        self.koc = KOC.objects.create(koc_id='K_ENC', user=user)


class EncryptedCharFieldTests(EncryptedFieldBase):
    def test_database_stores_ciphertext_but_model_reads_original(self):
        self.koc.bank_account = ACCOUNT
        self.koc.save()
        raw = _raw(self.koc)
        self.assertTrue(raw.startswith(ENCRYPTED_PREFIX))
        self.assertNotIn(ACCOUNT, raw)
        self.assertEqual(KOC.objects.get(pk=self.koc.pk).bank_account, ACCOUNT)

    def test_values_query_also_decrypts(self):
        KOC.objects.filter(pk=self.koc.pk).update(bank_account=ACCOUNT)
        self.assertEqual(KOC.objects.values_list('bank_account', flat=True).get(pk=self.koc.pk), ACCOUNT)

    def test_empty_value_stays_empty(self):
        self.koc.save()
        self.assertEqual(_raw(self.koc), '')
        self.assertTrue(KOC.objects.filter(pk=self.koc.pk, bank_account='').exists())

    def test_longest_input_fits_column(self):
        self.assertLessEqual(len(encrypt_value('9' * 50)), ENCRYPTED_COLUMN_LENGTH)
        self.assertLessEqual(len(encrypt_value('😀' * 50)), ENCRYPTED_COLUMN_LENGTH)

    def test_substring_lookup_is_rejected(self):
        with self.assertRaises(FieldError):
            KOC.objects.filter(bank_account__contains='123').exists()

    def test_legacy_plaintext_still_readable(self):
        _set_raw(self.koc, ACCOUNT)
        self.assertEqual(KOC.objects.get(pk=self.koc.pk).bank_account, ACCOUNT)

    @override_settings(FIELD_ENCRYPTION_ALLOW_PLAINTEXT=False)
    def test_plaintext_rejected_after_migration_is_finished(self):
        _set_raw(self.koc, ACCOUNT)
        with self.assertRaises(FieldDecryptError):
            KOC.objects.get(pk=self.koc.pk)

    def test_wrong_key_raises_without_leaking_value(self):
        self.koc.bank_account = ACCOUNT
        self.koc.save()
        with override_settings(FIELD_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
            with self.assertRaises(FieldDecryptError) as caught:
                KOC.objects.get(pk=self.koc.pk)
        self.assertNotIn(ACCOUNT, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_missing_key_refuses_to_write_plaintext(self):
        self.koc.bank_account = ACCOUNT
        with override_settings(FIELD_ENCRYPTION_KEYS=[]):
            with self.assertRaises(ImproperlyConfigured):
                self.koc.save()

    def test_key_rotation_reads_old_data_and_writes_with_new_key(self):
        old_key, new_key = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(FIELD_ENCRYPTION_KEYS=[old_key]):
            self.koc.bank_account = ACCOUNT
            self.koc.save()
        with override_settings(FIELD_ENCRYPTION_KEYS=[new_key, old_key]):
            koc = KOC.objects.get(pk=self.koc.pk)
            self.assertEqual(koc.bank_account, ACCOUNT)
            koc.save()
        with override_settings(FIELD_ENCRYPTION_KEYS=[new_key]):
            self.assertEqual(KOC.objects.get(pk=self.koc.pk).bank_account, ACCOUNT)


class InputLengthTests(TestCase):
    def test_model_field_still_limits_original_length(self):
        field = Vendor._meta.get_field('bank_account')
        self.assertEqual(field.max_length, 50)
        self.assertEqual(field.db_type(connection), f'varchar({ENCRYPTED_COLUMN_LENGTH})')

    def test_koc_profile_rejects_too_long_account(self):
        serializer = UpdateKOCProfileSerializer(data={'user_id': 'U1', 'bank_account': '1' * 51})
        self.assertFalse(serializer.is_valid())
        self.assertIn('bank_account', serializer.errors)


class EncryptBankAccountsCommandTests(EncryptedFieldBase):
    def setUp(self):
        super().setUp()
        _set_raw(self.koc, ACCOUNT)

    def test_dry_run_counts_without_writing(self):
        output = _run_command('--dry-run')
        self.assertIn('會轉換 1 筆', output)
        self.assertEqual(_raw(self.koc), ACCOUNT)

    def test_encrypts_and_never_prints_account(self):
        output = _run_command()
        self.assertTrue(_raw(self.koc).startswith(ENCRYPTED_PREFIX))
        self.assertEqual(KOC.objects.get(pk=self.koc.pk).bank_account, ACCOUNT)
        self.assertNotIn(ACCOUNT, output)

    def test_running_twice_does_not_change_anything(self):
        _run_command()
        first = _raw(self.koc)
        output = _run_command()
        self.assertEqual(_raw(self.koc), first)
        self.assertIn('已轉換 0 筆', output)

    def test_also_encrypts_tax_forms_and_payouts(self):
        form = RemunerationForm.objects.create(koc=self.koc, amount=100, submitted_at=timezone.now())
        payout = Payouts.objects.create(koc=self.koc.user, amount=100, status='pending', payout_date='2026-11-01')
        with connection.cursor() as cursor:
            cursor.execute(f'UPDATE {RemunerationForm._meta.db_table} SET bank_account = %s', [ACCOUNT])
            cursor.execute(f'UPDATE {Payouts._meta.db_table} SET bank_account = %s', [ACCOUNT])
        _run_command()
        for model, pk in ((RemunerationForm, form.pk), (Payouts, payout.pk)):
            with connection.cursor() as cursor:
                cursor.execute(f'SELECT bank_account FROM {model._meta.db_table}')
                self.assertTrue(cursor.fetchone()[0].startswith(ENCRYPTED_PREFIX))
            self.assertEqual(model.objects.get(pk=pk).bank_account, ACCOUNT)

    def test_reverse_restores_plaintext(self):
        _run_command()
        _run_command('--reverse')
        self.assertEqual(_raw(self.koc), ACCOUNT)

    def test_reverse_with_wrong_key_reports_failure_and_keeps_data(self):
        _run_command()
        before = _raw(self.koc)
        with override_settings(FIELD_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
            with self.assertRaises(CommandError):
                _run_command('--reverse')
        self.assertEqual(_raw(self.koc), before)
