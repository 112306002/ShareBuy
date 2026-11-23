"""勞務報酬單：未申報金額、申報資料、上傳與下載勞報單檔案"""
import logging
from datetime import timedelta

from api.account_security import require_password
from api.bank_accounts import (
    bank_info_changed, mask_bank_account, notify_bank_change,
    validate_bank_account_input, validate_bank_code_input,
)
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, Sum
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from api.models import KOC, Earnings, RemunerationForm, RemunerationFormFile
from ..constants import (
    REMUNERATION_SERVICE_CONTENT,
    RETURN_REQUEST_WINDOW_DAYS,
)
from api.tax_form_files import (
    TaxFormFileError,
    file_response,
    read_tax_form_upload,
    serialize_tax_form_file,
    store_tax_form_file,
)

logger = logging.getLogger(__name__)


def _undeclared_earnings_qs(koc):
    """
    這個 KOC 還沒掛到任何勞務報酬單上的分潤。只算 withdrawable（已經計入
    KocWallet.balance_available）的分潤——pending 是改制前的舊資料殘留，現在的分潤
    建立時一律直接是 withdrawable，不會再有新的 pending。不過濾的話，舊的 pending
    分潤會被算進申報金額，但它根本沒進可提領餘額，審核通過後用 balance_available
    反推確定撥款金額時就會對不起來（申報的比實際能撥款的多）。
    """
    return Earnings.objects.filter(
        user=koc.user, remuneration_form__isnull=True, status='withdrawable'
    )


def _inspection_window_cutoff():
    """訂單送達時間早於這個時點，鑑賞期（RETURN_REQUEST_WINDOW_DAYS 天）就已經過了。"""
    return timezone.now() - timedelta(days=RETURN_REQUEST_WINDOW_DAYS)


def _declarable_earnings_qs(koc):
    """
    這個 KOC 可以拿去申報勞務報酬單的分潤：還沒掛到任何勞報單、withdrawable，
    且對應訂單已經過了鑑賞期（送達起算 RETURN_REQUEST_WINDOW_DAYS 天）。鑑賞期內
    還有被消費者退貨、分潤被收回的風險，不能讓 KOC 先申報、簽名送出去才發現這筆
    錢其實保不住——delivered_at 沒填的（理論上不會發生，完成訂單前一定要先送達）
    保守當作鑑賞期還沒過，一律不給申報。
    """
    return _undeclared_earnings_qs(koc).filter(
        order__delivered_at__isnull=False,
        order__delivered_at__lte=_inspection_window_cutoff(),
    )


def _get_undeclared_amount(koc):
    """已過鑑賞期、可以申報的分潤加總（見 _declarable_earnings_qs）。"""
    return _declarable_earnings_qs(koc).aggregate(total=Sum('amount'))['total'] or 0


def _get_pending_inspection_amount(koc):
    """
    訂單已完成、分潤已入帳，但對應訂單還在鑑賞期（送達起算 RETURN_REQUEST_WINDOW_DAYS
    天）內，還有被退貨收回的風險，所以還不能申報勞務報酬單。
    """
    return _undeclared_earnings_qs(koc).filter(
        Q(order__delivered_at__isnull=True) | Q(order__delivered_at__gt=_inspection_window_cutoff())
    ).aggregate(total=Sum('amount'))['total'] or 0


def _get_unapproved_declared_amount(koc):
    """
    這個 KOC 已經申報（掛在某張勞務報酬單上），但那張單還沒被平台審核通過
    （還在待審核，或曾被退回還沒重新審核通過）的分潤加總。

    這筆錢雖然已經不算「未申報」，但平台還沒確認這張單，依規定也還不能
    真的撥款出去（見 request_payout 的審核通過檢查）。
    """
    return Earnings.objects.filter(
        user=koc.user, remuneration_form__isnull=False
    ).exclude(remuneration_form__status='approved').aggregate(total=Sum('amount'))['total'] or 0


def _get_open_form(koc):
    """
    這個 KOC 目前「進行中」的勞報單：審核中、或被退回還沒重新送出的那一張。
    正常情況下同時間只會有一張（送出後要等審核完才能再開下一張，見 submit_tax_form_file），
    所以直接抓最新一筆即可。
    """
    return (
        RemunerationForm.objects
        .filter(koc=koc)
        .exclude(status='approved')
        .order_by('-created_at')
        .first()
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def get_tax_form_data(request):
    """
    取得勞務報酬單所需資料，給前端用瀏覽器直接渲染/列印成單據
    （不再由後端產生 PDF）。
    URL: /koc/mission/taxFormData?User_id=xxx&form_id=1（form_id 可省略）

    帶 form_id：查看某一張「已經送出過」的勞報單當時申報的金額與時間。
    不帶 form_id：預覽「現在馬上申報／重新提交的話」會是多少錢——目前所有還沒申報過、
    且已經過了鑑賞期（可申報，見 _get_undeclared_amount）的分潤加總，若剛好有一張
    被退回、待重新提交的單，會一併加上那張單的金額（跟 submit_tax_form_file 重新
    提交時的合併邏輯一致），給 KOC 在正式送出檔案前先把單子印出來看金額用。

    只回傳系統裡目前有的資料；身分證字號、代扣稅額、二代健保費、執行業務代號
    這些系統沒有收集或不計算的欄位，前端會顯示成空白手填欄位。
    """
    user_id = request.query_params.get('User_id')
    form_id = request.query_params.get('form_id')

    if not user_id:
        return Response({'success': False, 'err': 'User_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.select_related('user').get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的 KOC'}, status=http_status.HTTP_404_NOT_FOUND)

    if form_id:
        try:
            form = RemunerationForm.objects.get(form_id=form_id)
        except RemunerationForm.DoesNotExist:
            return Response({'success': False, 'err': '找不到對應的勞報單'}, status=http_status.HTTP_404_NOT_FOUND)

        if form.koc_id != koc.koc_id:
            return Response({'success': False, 'err': '無權限查看此勞報單'}, status=http_status.HTTP_403_FORBIDDEN)

        amount = form.amount
        submitted_at = form.submitted_at
    else:
        amount = _get_undeclared_amount(koc)
        open_form = _get_open_form(koc)
        if open_form and open_form.status == 'rejected':
            amount += open_form.amount
        submitted_at = timezone.now()

    koc_user = koc.user

    return Response({
        'success': True,
        'err': '',
        'koc_name': koc_user.display_name or koc_user.name,
        'koc_phone': koc_user.phone,
        'koc_email': koc_user.email,
        'koc_address': koc.address,
        'service_content': REMUNERATION_SERVICE_CONTENT,
        'submitted_at': submitted_at.strftime('%Y-%m-%d') if submitted_at else None,
        'amount': amount,
        # 給「沿用這個帳戶」顯示用，完整帳號不傳到瀏覽器；沿用時由後端直接帶入
        'bank_code': koc.bank_number,
        'bank_account_masked': mask_bank_account(koc.bank_account),
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def submit_tax_form_file(request):
    """
    KOC 申報勞務報酬單：上傳簽好的勞報單檔案（multipart：User_id、file），
    把「目前所有已過鑑賞期、還沒申報過的分潤」（見 _declarable_earnings_qs）加總成
    一筆金額，開一張新的單。還在鑑賞期內的分潤有被退貨收回的風險，不會被算進來。
    URL: /koc/mission/submitTaxFormFile

    檔案存在 R2 私有空間，每次提交都新增一筆 RemunerationFormFile（舊的保留）。
    同時間只能有一張進行中的單：如果上一張還在審核中，不能再開新的；如果上一張被
    退回，只能在同一張單上重新提交（換檔案、重新送審）——這時候會順便把退回期間
    新累積、且已過鑑賞期的未申報分潤一起併進這張單，金額可能因此變大。回傳的
    amount_changed 會標示金額是否因此變動，前端要提醒 KOC 金額變了的話記得重新
    列印、簽名。
    """
    user_id = request.data.get('User_id')
    if not user_id:
        return Response({'success': False, 'err': 'User_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.select_related('user').get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的 KOC'}, status=http_status.HTTP_404_NOT_FOUND)

    try:
        data, ext, content_type, file_name = read_tax_form_upload(request.FILES.get('file'))
    except TaxFormFileError as error:
        return Response({'success': False, 'err': str(error)}, status=http_status.HTTP_400_BAD_REQUEST)

    open_form = _get_open_form(koc)
    if open_form and open_form.status == 'pending_review':
        return Response({'success': False, 'err': '您已有一張審核中的勞務報酬單，請等候審核結果'}, status=http_status.HTTP_400_BAD_REQUEST)
    # 先擋掉一定會失敗的申報，避免白白把檔案傳上 R2
    if not open_form and not _declarable_earnings_qs(koc).exists():
        return Response({'success': False, 'err': '目前沒有可申報的分潤'}, status=http_status.HTTP_400_BAD_REQUEST)

    bank_changed = False
    # 每次申報都要 KOC 確認收款帳戶：沿用個人資料的帳戶，或改用新帳戶。
    # 財務核准撥款時用的就是這裡存進勞報單的帳戶
    if str(request.data.get('Use_saved_bank', '')).lower() == 'true':
        bank_code, bank_account = koc.bank_number, koc.bank_account
        if not bank_code or not bank_account:
            return Response({'success': False, 'err': '尚未設定銀行帳戶，請改用新帳戶'}, status=http_status.HTTP_400_BAD_REQUEST)
    else:
        bank_code = (request.data.get('Bank_code') or '').strip()
        bank_account = (request.data.get('Bank_account') or '').strip()
        if not bank_code or not bank_account:
            return Response({'success': False, 'err': '請填寫收款銀行代碼與帳戶號碼'}, status=http_status.HTTP_400_BAD_REQUEST)
        try:
            validate_bank_code_input(bank_code)
            validate_bank_account_input(bank_account)
        except serializers.ValidationError as error:
            return Response({'success': False, 'err': str(error.detail[0])}, status=http_status.HTTP_400_BAD_REQUEST)
        if bank_info_changed(
            {'Bank_code': koc.bank_number, 'Bank_account': koc.bank_account},
            {'Bank_code': bank_code, 'Bank_account': bank_account},
        ):
            denied = require_password(
                f'koc:{koc.koc_id}', koc.user.password, request.data.get('Current_password'), '變更銀行帳戶',
            )
            if denied:
                return denied
            bank_changed = True

    try:
        stored = store_tax_form_file(data, ext, koc.koc_id)
    except Exception:
        logger.exception('勞報單檔案上傳 R2 失敗（koc_id=%s）', koc.koc_id)
        return Response({'success': False, 'err': '檔案上傳失敗，請稍後再試'}, status=http_status.HTTP_502_BAD_GATEWAY)

    def record_file(form):
        return RemunerationFormFile.objects.create(
            form=form,
            file_key=stored['key'],
            file_name=file_name,
            content_type=content_type,
            size=stored['size'],
            sha256=stored['sha256'],
            amount=form.amount,
        )

    now = timezone.now()
    amount_changed = False

    if open_form:
        # 重新提交被退回的單：換檔案、重置審核狀態，並把退回期間新累積的未申報
        # 分潤一起併進這張單（同一張單、同一個 form_id，不是開新單）。
        with transaction.atomic():
            form = RemunerationForm.objects.select_for_update().get(pk=open_form.pk)
            previous_amount = form.amount

            newly_undeclared = _declarable_earnings_qs(koc).select_for_update()
            additional = newly_undeclared.aggregate(total=Sum('amount'))['total'] or 0

            if additional > 0:
                newly_undeclared.update(remuneration_form=form)
                form.amount = previous_amount + additional

            form.status = 'pending_review'
            form.submitted_at = now
            form.reject_reason = None
            form.reviewed_at = None
            form.reviewed_by_admin_id = None
            form.bank_code = bank_code
            form.bank_account = bank_account
            form.save(update_fields=[
                'amount', 'status', 'submitted_at',
                'reject_reason', 'reviewed_at', 'reviewed_by_admin_id',
                'bank_code', 'bank_account',
            ])
            file_record = record_file(form)
            amount_changed = form.amount != previous_amount
    else:
        with transaction.atomic():
            # 用 select_for_update 鎖住還沒申報過的分潤，避免跟同一時間另一次
            # 申報請求重複計入同一筆分潤
            undeclared_earnings = _declarable_earnings_qs(koc).select_for_update()
            total = undeclared_earnings.aggregate(total=Sum('amount'))['total'] or 0

            if total <= 0:
                return Response({'success': False, 'err': '目前沒有可申報的分潤'}, status=http_status.HTTP_400_BAD_REQUEST)

            form = RemunerationForm.objects.create(
                koc=koc,
                amount=total,
                status='pending_review',
                submitted_at=now,
                bank_code=bank_code,
                bank_account=bank_account,
            )
            undeclared_earnings.update(remuneration_form=form)
            file_record = record_file(form)

    # 順便更新個人資料的銀行欄位，當作「上次申報用過的」預設值，下次申報開表單時
    # 可以先帶出來，但送出時 KOC 還是要重新確認過一次（見上方必填檢查）。
    if koc.bank_number != bank_code or koc.bank_account != bank_account:
        koc.bank_number = bank_code
        koc.bank_account = bank_account
        koc.save(update_fields=['bank_number', 'bank_account'])
    if bank_changed:
        notify_bank_change(koc.user.display_name or koc.user.name, [koc.user.email], bank_code, bank_account)

    return Response({
        'success': True,
        'err': '',
        'form_id': form.form_id,
        'amount': form.amount,
        'amount_changed': amount_changed,
        'tax_form_status': form.status,
        'tax_form_file': serialize_tax_form_file(file_record),
    }, status=http_status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def koc_tax_form_file(request):
    """
    KOC 查看自己上傳過的勞報單檔案（只能看自己的）。
    URL: /koc/mission/taxFormFile?User_id=&file_id=
    """
    user_id = request.query_params.get('User_id')
    file_id = request.query_params.get('file_id')
    if not user_id or not file_id:
        return Response({'success': False, 'err': 'User_id、file_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    file_record = (
        RemunerationFormFile.objects.select_related('form__koc')
        .filter(file_id=file_id).first()
    )
    if not file_record:
        return Response({'success': False, 'err': '找不到這個檔案'}, status=http_status.HTTP_404_NOT_FOUND)
    if str(file_record.form.koc.user_id) != str(user_id):
        return Response({'success': False, 'err': '無權查看這個檔案'}, status=http_status.HTTP_403_FORBIDDEN)

    response = file_response(file_record)
    if response is None:
        return Response({'success': False, 'err': '檔案讀取失敗，請稍後再試'}, status=http_status.HTTP_502_BAD_GATEWAY)
    return response


@api_view(['GET'])
@permission_classes([AllowAny])
def get_remuneration_forms(request):
    """
    KOC 的勞務報酬單申報紀錄列表（查看報酬單頁面用）。
    URL: /koc/revenue/getRemunerationForms?user_id=xxx
    """
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({'success': False, 'err': 'user_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的 KOC'}, status=http_status.HTTP_404_NOT_FOUND)

    forms = RemunerationForm.objects.filter(koc=koc).prefetch_related('files').order_by('-created_at')

    return Response({
        'success': True,
        'err': '',
        'undeclared_amount': _get_undeclared_amount(koc),
        'forms': [
            {
                'form_id': form.form_id,
                'amount': form.amount,
                'status': form.status,
                # 舊流程的雲端連結（新的單是空字串），新的單看 latest_file
                'cloud_link_url': form.cloud_link_url,
                'latest_file': (
                    serialize_tax_form_file(form.files.all()[0]) if form.files.all() else None
                ),
                'submitted_at': form.submitted_at,
                'reviewed_at': form.reviewed_at,
                'reject_reason': form.reject_reason,
            }
            for form in forms
        ],
    }, status=http_status.HTTP_200_OK)
