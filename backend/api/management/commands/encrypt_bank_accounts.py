"""
一次性補跑腳本：把 KOC、Vendor、勞報單、撥款單的 bank_account 舊明文就地加密。

要先部署新版程式並跑完 migrate（欄位加長），也要設定好 FIELD_ENCRYPTION_KEY。

安全性：
    已經加密的資料會跳過，可以重複執行。每筆寫入前先確認解密後和原文一致，
    寫入時也比對舊值，執行期間使用者剛好改了帳號就跳過那筆，不會蓋掉新資料。
    輸出只有筆數，不會印出帳號。

用法：
    python manage.py encrypt_bank_accounts --dry-run    # 先看有幾筆會被轉換，不寫入
    python manage.py encrypt_bank_accounts              # 正式執行
    python manage.py encrypt_bank_accounts --reverse    # 出問題時解回明文（可搭配 --dry-run）
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from api.encrypted_fields import FieldDecryptError, decrypt_value, encrypt_value, is_encrypted
from api.models import KOC, Payouts, RemunerationForm, Vendor

TARGETS = [(KOC, 'bank_account'), (Vendor, 'bank_account'), (RemunerationForm, 'bank_account'), (Payouts, 'bank_account')]


def _convert(raw, reverse):
    """回傳要寫回去的值；不需要轉換回傳 None"""
    if not raw or is_encrypted(raw) != reverse:
        return None
    if reverse:
        return decrypt_value(raw)
    encrypted = encrypt_value(raw)
    if decrypt_value(encrypted) != raw:
        raise FieldDecryptError('加密後解不回原文，請檢查 FIELD_ENCRYPTION_KEY')
    return encrypted


class Command(BaseCommand):
    help = '把銀行帳號的舊明文加密（--reverse 解回明文）'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='只統計筆數，不寫入資料庫')
        parser.add_argument('--reverse', action='store_true', help='把密文解回明文')

    def handle(self, *args, **options):
        failed = 0
        for model, field_name in TARGETS:
            failed += self._process(model, field_name, options['dry_run'], options['reverse'])
        if failed:
            raise CommandError(f'有 {failed} 筆處理失敗，請檢查 FIELD_ENCRYPTION_KEY 後重新執行')

    def _process(self, model, field_name, dry_run, reverse):
        # 直接讀欄位原始內容：透過 model 讀取會自動解密，分不出是明文還是密文
        quote = connection.ops.quote_name
        table = quote(model._meta.db_table)
        pk_column = quote(model._meta.pk.column)
        column = quote(model._meta.get_field(field_name).column)
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT {pk_column}, {column} FROM {table}')
            rows = cursor.fetchall()

        converted = skipped = changed_meanwhile = failed = 0
        for pk, raw in rows:
            try:
                new_value = _convert(raw, reverse)
            except FieldDecryptError:
                failed += 1
                continue
            if new_value is None:
                skipped += 1
                continue
            if dry_run:
                converted += 1
                continue
            with connection.cursor() as cursor:
                cursor.execute(
                    f'UPDATE {table} SET {column} = %s WHERE {pk_column} = %s AND {column} = %s',
                    [new_value, pk, raw],
                )
                if cursor.rowcount:
                    converted += 1
                else:
                    changed_meanwhile += 1

        action = '會轉換' if dry_run else '已轉換'
        self.stdout.write(
            f'{model.__name__}.{field_name}：共 {len(rows)} 筆，{action} {converted} 筆，'
            f'不需轉換 {skipped} 筆，執行中被修改 {changed_meanwhile} 筆，失敗 {failed} 筆'
        )
        return failed
