"""KOC 撥款：撥款申請與批次、電子簽核紀錄、活動分潤結算、勞務報酬單審核"""
import logging
from django.conf import settings

from django.utils import timezone
from django.db import transaction
from django.db.models import Sum

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Transactions,
    AdminAuditLogs,
    KOC,
    Earnings,
    KocWallet,
    RemunerationForm,
    RemunerationFormFile,
    Payouts,
    PayoutSignature,
)

from api.views.constants import REMUNERATION_SERVICE_CONTENT, MIN_PAYOUT_AMOUNT
from api.emails import send_tax_form_rejected_email
from api.bank_accounts import mask_bank_account
from api.notifications import create_notification
from api.payout_signature import (
    create_payout_signature,
    serialize_payout_signature,
    store_signature_image,
    validate_signature_request,
)
from api.views.koc import _get_pending_inspection_amount, _get_undeclared_amount, _get_unapproved_declared_amount
from api.auth_tokens import current_id
from api.tax_form_files import file_response, serialize_tax_form_file
from ._roles import FINANCE_ADMIN_ROLES, admin_role_required, require_admin_role
from .vendor_finance import _complete_due_orders

logger = logging.getLogger(__name__)


# ==============================================================================
# KOC 撥款申請：後台處理（比照廠商那一套，補上原本缺的後台端點）
# GET  /platform/koc/payouts              列出 KOC 撥款申請
# POST /platform/koc/payout/confirm       把撥款申請標記為完成或失敗
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_koc_payouts(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    payout_status = request.query_params.get('status', 'pending')

    payouts = (
        Payouts.objects
        .select_related('koc')
        .prefetch_related('remuneration_form__files')
        .order_by('-payout_date')
    )

    if payout_status:
        payouts = payouts.filter(status=payout_status)

    result = []
    for p in payouts:
        user = p.koc
        form = p.remuneration_form
        result.append({
            'Payout_id': p.payout_id,
            'Koc_user_id': user.user_id,
            'Koc_name': user.display_name or user.name,
            # 這筆撥款產生當下複製的帳戶快照（見 admin_generate_koc_payouts），
            # 不是 KOC 個人資料目前的值
            'Bank_display': (
                f"{p.bank_code} {mask_bank_account(p.bank_account)}" if p.bank_account else '未設定'
            ),
            # 這筆撥款的銀行帳戶是從哪張勞報單來的，財務可以直接開啟核對
            'Remuneration_form_id': form.form_id if form else None,
            'Remuneration_form_files': (
                [serialize_tax_form_file(f) for f in form.files.all()] if form else []
            ),
            'Amount': p.amount,
            'Payout_date': p.payout_date,
            'Status': p.status,
        })

    return Response(result, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_confirm_koc_payout(request):
    # 必須完成電子簽核（Password / Agree / Signature_image）
    admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
    if err:
        return err

    payout_id = request.data.get('payout_id')
    new_status = request.data.get('status')  # 'completed' 或 'failed'
    action_reason = request.data.get('Action_reason')

    if new_status not in ('completed', 'failed'):
        return Response({
            'success': False,
            'err': "status 必須是 'completed' 或 'failed'"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        payout = Payouts.objects.select_related('koc__koc_profile').get(payout_id=payout_id)
    except Payouts.DoesNotExist:
        return Response({
            'success': False,
            'err': '找不到這筆撥款申請'
        }, status=status.HTTP_404_NOT_FOUND)

    if payout.status != 'pending':
        return Response({
            'success': False,
            'err': f'這筆撥款申請已經是「{payout.status}」狀態，不能重複處理'
        }, status=status.HTTP_400_BAD_REQUEST)

    signature_png, err = validate_signature_request(request, admin_obj)
    if err:
        return err

    stored_image, err = store_signature_image(signature_png, 'koc_payout', payout.payout_id)
    if err:
        return err

    koc = getattr(payout.koc, 'koc_profile', None)

    with transaction.atomic():
        # 鎖住再檢查一次，避免兩個人同時簽核同一筆撥款
        locked_status = Payouts.objects.select_for_update().values_list('status', flat=True).get(pk=payout.pk)
        if locked_status != 'pending':
            return Response({
                'success': False,
                'err': f'這筆撥款申請已經是「{locked_status}」狀態，不能重複處理'
            }, status=status.HTTP_400_BAD_REQUEST)

        payout.status = new_status
        payout.save(update_fields=['status'])

        # 如果匯款失敗，錢要退回 KOC 的可提領餘額（退回撥款當時扣掉的金額，
        # 不能讓錢憑空消失）。
        if new_status == 'failed' and koc:
            wallet, _ = KocWallet.objects.select_for_update().get_or_create(koc=koc)
            wallet.balance_available = wallet.balance_available + payout.amount
            wallet.save(update_fields=['balance_available', 'updated_at'])

            Transactions.objects.create(
                koc_wallet=wallet,
                type="withdraw_failed_refund",
                amount=payout.amount,
                reference_type="payout",
                reference_id=str(payout.payout_id)
            )

        koc_user = payout.koc
        signature = create_payout_signature(
            request,
            admin_obj,
            payout_type='koc_payout',
            payout_ref_id=payout.payout_id,
            action=new_status,
            amount=payout.amount,
            payee_name=koc_user.display_name or koc_user.name,
            payload={
                'payout_id': payout.payout_id,
                'koc_user_id': koc_user.user_id,
                'koc_name': koc_user.display_name or koc_user.name,
                'account_name': koc_user.name or '',
                # 記實際要匯款的帳戶（撥款單快照），舊撥款單沒有快照才看個人資料
                'bank_number': payout.bank_code or (koc.bank_number if koc else '') or '',
                'bank_account_last5': (payout.bank_account or (koc.bank_account if koc else '') or '')[-5:],
                'amount': payout.amount,
                'payout_date': str(payout.payout_date),
                'previous_status': 'pending',
                'new_status': new_status,
                'note': action_reason or '',
            },
            stored_image=stored_image,
        )

        # 稽核紀錄：誰、對哪個 KOC 的哪一筆撥款申請、做了什麼判定
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='confirm_koc_payout_completed' if new_status == 'completed' else 'confirm_koc_payout_failed',
            tasks_id=str(payout.payout_id),
            koc=koc,
            action_reason=(
                (action_reason or f'撥款申請 #{payout.payout_id}，金額 NT$ {payout.amount}，標記為「{new_status}」')
                + f'（電子簽核 #{signature.signature_id}）'
            ),
        )

    return Response({
        'success': True,
        'err': '',
        'payout_id': payout.payout_id,
        'status': payout.status,
        'signature_id': signature.signature_id,
    }, status=status.HTTP_200_OK)


# ==============================================================================
# 撥款電子簽核紀錄
# GET /platform/payout-signatures          列表（可用 payout_type / payout_ref_id 篩選），不含簽名圖
# GET /platform/payout-signatures/detail   單筆（含簽名圖與 hash 驗證結果）
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_list_payout_signatures(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    signatures = PayoutSignature.objects.all()
    payout_type = request.query_params.get('payout_type')
    payout_ref_id = request.query_params.get('payout_ref_id')
    if payout_type:
        signatures = signatures.filter(payout_type=payout_type)
    if payout_ref_id:
        signatures = signatures.filter(payout_ref_id=str(payout_ref_id))

    try:
        limit = min(max(int(request.query_params.get('limit', 100)), 1), 500)
    except (TypeError, ValueError):
        limit = 100

    return Response({
        'success': True,
        'err': '',
        'signatures': [
            serialize_payout_signature(sig)
            for sig in signatures.order_by('-signed_at', '-signature_id')[:limit]
        ],
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_get_payout_signature(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    try:
        sig = PayoutSignature.objects.get(signature_id=request.query_params.get('signature_id'))
    except (PayoutSignature.DoesNotExist, ValueError, TypeError):
        return Response({
            'success': False,
            'err': '找不到這筆簽核紀錄'
        }, status=status.HTTP_404_NOT_FOUND)

    return Response({
        'success': True,
        'err': '',
        'signature': serialize_payout_signature(sig, include_image=True),
    }, status=status.HTTP_200_OK)


# ==============================================================================
# KOC 撥款改平台批次：原本 koc.request_payout 是 KOC 自己隨時申請提領，
# 現在改成由平台統一批次處理（例如每兩週跑一次）——KOC 不用也不能再自行
# 申請，只要把分潤申報到勞務報酬單、等平台審核通過即可。
#
# 這支會幫每一個「未申報金額 = 0 且已申報待確認金額 = 0（也就是錢包餘額
# 全部都已經審核通過）、確定撥款金額達最低提領門檻」的 KOC 各自建立一筆
# Payouts，把 balance_available 歸零、把對應金額的 withdrawable Earnings
# 標記為 transferred。收款帳戶不要求 KOC 另外在個人資料綁定，是寫在審核
# 通過的勞務報酬單文件上，財務人工核對文件後再去匯款。之後的後台流程
# （列表 admin_list_koc_payouts、匯出 admin_export_payout_transfers、
# 標記完成/失敗 admin_confirm_koc_payout）完全沿用既有的，不用另外改。
#
# 這支本身「不管日期」，只要被打就會立刻對所有符合條件的 KOC 跑一次；
# 實際「每兩週哪幾天跑」由外部排程系統設定。
#
# 權限：跟 admin_generate_vendor_payout_batch 一樣雙軌——帶 Admin_id 走
# 原本的角色檢查（後台可以放一顆「手動批次撥款」按鈕），沒帶就比對
# X-Cron-Token 這個 header 是否等於 settings.VENDOR_PAYOUT_CRON_TOKEN
# （這個 token 是共用的，不是只給 Vendor 撥款用）。
#
# POST /platform/koc/payouts/generate
# ==============================================================================

def _koc_display_name(koc):
    return (koc.user.display_name or koc.user.name) if koc.user_id else koc.koc_id


def _koc_payout_state(koc):
    """
    這位 KOC 現在能不能產生撥款（產生撥款與財務頁的摘要共用同一套規則）：
    - none：錢包沒有可撥的錢
    - pending_inspection：有分潤的訂單還在退貨鑑賞期內，連申報勞報單都還不能做
    - undeclared：已過鑑賞期，但還有分潤沒申報勞報單
    - unapproved：已申報但勞報單還沒審核通過（待審核或被退回）
    - too_small：都核准了，但金額未達最低撥款金額（跨行手續費 + 1）
    - ready：可以產生撥款

    這裡是整個錢包（balance_available）一起判斷，不是只看這次要撥的那幾筆：只要
    錢包裡還有任何一塊錢沒走完「過鑑賞期 → 申報 → 核准」，就不產生撥款，避免把
    還在鑑賞期內、隨時可能被退貨收回的分潤也一起撥出去。
    """
    try:
        balance = koc.wallet.balance_available
    except KocWallet.DoesNotExist:
        balance = 0
    pending_inspection = _get_pending_inspection_amount(koc)
    undeclared = _get_undeclared_amount(koc)
    unapproved = _get_unapproved_declared_amount(koc)
    if balance <= 0:
        state = 'none'
    elif pending_inspection > 0:
        state = 'pending_inspection'
    elif undeclared > 0:
        state = 'undeclared'
    elif unapproved > 0:
        state = 'unapproved'
    elif balance < MIN_PAYOUT_AMOUNT:
        state = 'too_small'
    else:
        state = 'ready'
    return {
        'state': state,
        'balance': balance,
        'pending_inspection_amount': pending_inspection,
        'undeclared_amount': undeclared,
        'unapproved_amount': unapproved,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_koc_payout_summary(request):
    """
    財務頁 KOC 分潤的摘要：
    - ready：勞報單都核准、可以產生撥款的金額與人數（按「產生本期 KOC 撥款」就會變成待撥款）
    - reviewing：已交勞報單、等財務審核的金額（勞報單審核頁處理）
    - rejected：勞報單被退回、等 KOC 重新上傳的金額
    - pending_inspection：訂單還在退貨鑑賞期內，還不能申報勞報單的分潤
    - undeclared：已過鑑賞期，但還沒申報勞報單的分潤
    - too_small：都核准了但未達最低撥款金額（累積到下次）
    URL: /platform/koc/payouts/summary
    """
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err
    _complete_due_orders()

    totals = {key: {'amount': 0, 'count': 0} for key in ('ready', 'pending_inspection', 'undeclared', 'too_small')}
    for koc in KOC.objects.select_related('user', 'wallet'):
        payout_state = _koc_payout_state(koc)
        if payout_state['state'] in ('ready', 'too_small'):
            totals[payout_state['state']]['amount'] += payout_state['balance']
            totals[payout_state['state']]['count'] += 1
        if payout_state['pending_inspection_amount'] > 0:
            totals['pending_inspection']['amount'] += payout_state['pending_inspection_amount']
            totals['pending_inspection']['count'] += 1
        if payout_state['undeclared_amount'] > 0:
            totals['undeclared']['amount'] += payout_state['undeclared_amount']
            totals['undeclared']['count'] += 1

    for form_status, key in (('pending_review', 'reviewing'), ('rejected', 'rejected')):
        forms = RemunerationForm.objects.filter(status=form_status)
        totals[key] = {
            'amount': int(forms.aggregate(total=Sum('amount'))['total'] or 0),
            'count': forms.count(),
        }

    return Response({
        'success': True,
        'err': '',
        'min_payout_amount': MIN_PAYOUT_AMOUNT,
        **totals,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_generate_koc_payouts(request):
    admin_obj = None
    _complete_due_orders()

    if request.data.get('Admin_id'):
        admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='data')
        if err:
            return err
    else:
        cron_token = request.headers.get('X-Cron-Token')
        expected_token = getattr(settings, 'VENDOR_PAYOUT_CRON_TOKEN', None)
        if not expected_token or cron_token != expected_token:
            return Response({
                'success': False,
                'err': '未授權：需要有效的 Admin_id 或 X-Cron-Token'
            }, status=status.HTTP_403_FORBIDDEN)

    generated = []
    skipped = []

    # 收款帳戶寫在勞務報酬單文件上，由財務人工核對匯款，不要求 KOC 另外在
    # 個人資料綁定 KOC.bank_account，所以這裡不篩選這個欄位。
    kocs = (
        KOC.objects
        .select_related('user', 'wallet')
    )

    for koc in kocs:
        payout_state = _koc_payout_state(koc)
        if payout_state['state'] == 'none':
            continue

        if payout_state['state'] in ('pending_inspection', 'undeclared', 'unapproved'):
            skipped.append({
                'koc_id': koc.koc_id,
                'koc_name': _koc_display_name(koc),
                'reason': (
                    '有分潤還在退貨鑑賞期內' if payout_state['state'] == 'pending_inspection'
                    else '還有分潤沒申報勞報單' if payout_state['state'] == 'undeclared'
                    else '勞報單還沒審核通過'
                ),
                'pending_inspection_amount': payout_state['pending_inspection_amount'],
                'undeclared_amount': payout_state['undeclared_amount'],
                'unapproved_amount': payout_state['unapproved_amount'],
            })
            continue

        wallet = koc.wallet

        with transaction.atomic():
            locked_wallet = KocWallet.objects.select_for_update().get(pk=wallet.pk)
            payout_amount = locked_wallet.balance_available

            if payout_amount < MIN_PAYOUT_AMOUNT:
                skipped.append({
                    'koc_id': koc.koc_id,
                    'koc_name': _koc_display_name(koc),
                    'reason': f'確定撥款金額未達 NT$ {MIN_PAYOUT_AMOUNT}，累積到下次再撥',
                    'amount': payout_amount,
                })
                continue

            locked_wallet.balance_available -= payout_amount
            locked_wallet.save(update_fields=['balance_available', 'updated_at'])

            # 收款帳戶改成從 KOC 最近一張「審核通過」的勞報單複製快照（每次申報都
            # 要求 KOC 重新確認過的帳戶），不再即時讀個人資料欄位——這位 KOC 能走到
            # 這裡代表 unapproved_amount 已經是 0，理論上一定找得到至少一張核准的單；
            # 真的找不到（例如這個欄位上線前就已核准的舊單）就留空字串，匯出 CSV
            # 時財務會看到帳戶是空的，需要自己再去對照紙本勞報單。
            latest_form = (
                RemunerationForm.objects
                .filter(koc=koc, status='approved')
                .order_by('-reviewed_at', '-submitted_at')
                .first()
            )

            payout = Payouts.objects.create(
                koc=koc.user,
                amount=payout_amount,
                payout_date=timezone.localdate(),
                status='pending',
                bank_code=latest_form.bank_code if latest_form else '',
                bank_account=latest_form.bank_account if latest_form else '',
                remuneration_form=latest_form,
            )

            # 把這筆撥款金額對應到的「可提領」分潤標記為已轉帳，
            # 依建立時間先後扣抵，扣到撥款金額為止
            remaining = payout_amount
            withdrawable_earnings = (
                Earnings.objects
                .filter(user=koc.user, status='withdrawable')
                .order_by('created_at')
            )
            for earning in withdrawable_earnings:
                if remaining <= 0:
                    break
                earning.status = 'transferred'
                earning.save(update_fields=['status'])
                remaining -= earning.amount

        generated.append({
            'koc_id': koc.koc_id,
            'payout_id': payout.payout_id,
            'amount': payout_amount,
        })

    if admin_obj:
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='generate_koc_payouts',
            action_reason=f'批次產生 KOC 撥款 {len(generated)} 筆，略過 {len(skipped)} 筆',
        )

    return Response({
        'success': True,
        'err': '',
        'generated_count': len(generated),
        'generated': generated,
        'skipped_count': len(skipped),
        'skipped': skipped,
    }, status=status.HTTP_200_OK)


# ==============================================================================

# 舊排程名稱直接指向新制結算產生端點；避免在 DRF @api_view wrapper 內再次呼叫另一個 wrapper。


# ==============================================================================
# 活動結算：活動結束後，把該活動所有「可提領」的分潤一次匯入 KOC 錢包
# POST /platform_admin/campaign/settle-earnings
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def admin_get_earnings(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    earnings = Earnings.objects.select_related(
        'user', 'kocmission__application__campaign'
    ).order_by('-created_at')

    result = []
    for earning in earnings:
        campaign = None
        if earning.kocmission and earning.kocmission.application:
            campaign = earning.kocmission.application.campaign

        result.append({
            'Earnings_id': earning.earnings_id,
            'KOCMission_id': earning.kocmission_id,
            'Influencer_id': earning.user_id,
            'Influencer_name': earning.user.name if earning.user else None,
            'Campaign_id': str(campaign.campaign_id) if campaign else None,
            'Campaign_name': campaign.name if campaign else None,
            'amount': earning.amount,
            'status': earning.status,
            'created_at': earning.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# ==============================================================================
# 勞務報酬單（勞報單）審核
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_get_tax_forms(request):
    """
    勞報單列表，給平台/財務審核用。
    URL: /platform/taxForms/getlist?status=pending_review（status 可省略，省略就回全部）
    """
    status_filter = request.query_params.get('status')

    valid_statuses = {choice[0] for choice in RemunerationForm.STATUS_CHOICES}
    if status_filter and status_filter not in valid_statuses:
        return Response({
            'success': False,
            'err': f"status 必須是 {', '.join(sorted(valid_statuses))} 其中之一"
        }, status=status.HTTP_400_BAD_REQUEST)

    forms = RemunerationForm.objects.select_related('koc__user').prefetch_related('files').order_by('-submitted_at')

    if status_filter:
        forms = forms.filter(status=status_filter)

    result = []
    for form in forms:
        koc_user = form.koc.user if form.koc else None

        result.append({
            'form_id': form.form_id,
            'koc_id': form.koc_id,
            'koc_name': (koc_user.display_name or koc_user.name) if koc_user else '',
            'service_content': REMUNERATION_SERVICE_CONTENT,
            'amount': form.amount,
            # KOC 申報當下輸入的收款帳戶，審核時財務可以跟上傳的勞報單檔案核對是否一致
            'bank_code': form.bank_code,
            'bank_account': form.bank_account,
            'status': form.status,
            # 舊流程的雲端連結（新的單是空字串）；新的單看 files（新到舊，第一筆是目前送審的檔案）
            'cloud_link_url': form.cloud_link_url,
            'files': [serialize_tax_form_file(f) for f in form.files.all()],
            'submitted_at': form.submitted_at,
            'reviewed_at': form.reviewed_at,
            'reject_reason': form.reject_reason,
        })

    return Response({
        'success': True,
        'err': '',
        'forms': result,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_review_tax_form(request):
    """
    平台/財務審核勞報單：通過或退回。
    URL: /platform/taxForms/review

    Request:
    {
        "form_id": 1,
        "admin_id": "1",
        "action": "approve" | "reject",
        "reject_reason": "簽名不清楚"   # action=reject 時必填
    }
    """
    form_id = request.data.get('form_id')
    admin_id = request.data.get('admin_id')
    action = request.data.get('action')
    reject_reason = (request.data.get('reject_reason') or '').strip()

    if not form_id:
        return Response({'success': False, 'err': 'form_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if not admin_id:
        return Response({'success': False, 'err': 'admin_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    if action not in ('approve', 'reject'):
        return Response({'success': False, 'err': "action 必須是 'approve' 或 'reject'"}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'reject' and not reject_reason:
        return Response({'success': False, 'err': '退回時必須填寫原因'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        form = RemunerationForm.objects.select_related('koc__user').get(form_id=form_id)
    except RemunerationForm.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的勞報單'}, status=status.HTTP_404_NOT_FOUND)

    if form.status == 'approved':
        return Response({'success': False, 'err': '此勞報單已經審核通過，無法再次審核'}, status=status.HTTP_400_BAD_REQUEST)

    form.status = 'approved' if action == 'approve' else 'rejected'
    form.reviewed_at = timezone.now()
    # 審核人記登入的管理員（middleware 已確認參數的 admin_id 就是本人）
    form.reviewed_by_admin_id = str(current_id(request, 'admin') or admin_id)
    form.reject_reason = reject_reason if action == 'reject' else None
    form.save(update_fields=['status', 'reviewed_at', 'reviewed_by_admin_id', 'reject_reason'])
    # 審核結果也記在這次提交的檔案上，之後重新提交時才查得到「哪一份因為什麼被退回」
    latest_file = form.files.order_by('-file_id').first()
    if latest_file:
        latest_file.review_status = form.status
        latest_file.reject_reason = form.reject_reason
        latest_file.reviewed_at = form.reviewed_at
        latest_file.save(update_fields=['review_status', 'reject_reason', 'reviewed_at'])

    if action == 'reject':
        koc_user = form.koc.user if form.koc else None
        if koc_user and koc_user.email:
            try:
                send_tax_form_rejected_email(koc_user, form.amount, reject_reason)
            except Exception:
                logger.exception('勞報單退回通知信寄送失敗：form_id=%s', form.form_id)

    if form.koc:
        create_notification(
            user=form.koc.user,
            category='koc',
            title='勞務報酬單審核通過' if action == 'approve' else '勞務報酬單被退回',
            body=(
                f'您申報的 NT$ {form.amount:,} 勞務報酬單已審核通過。'
                if action == 'approve'
                else f'您申報的 NT$ {form.amount:,} 勞務報酬單被退回：{reject_reason}'
            ),
            reference_type='tax_form_records',
        )

    return Response({
        'success': True,
        'err': '',
        'form_id': form.form_id,
        'status': form.status,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(FINANCE_ADMIN_ROLES)
def admin_tax_form_file(request):
    """
    財務查看 KOC 上傳的勞報單檔案（含退回前的舊版本）。
    URL: /platform/taxForms/file?file_id=
    """
    file_id = request.query_params.get('file_id')
    if not file_id:
        return Response({'success': False, 'err': 'file_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    file_record = RemunerationFormFile.objects.filter(file_id=file_id).first()
    if not file_record:
        return Response({'success': False, 'err': '找不到這個檔案'}, status=status.HTTP_404_NOT_FOUND)
    response = file_response(file_record)
    if response is None:
        return Response({'success': False, 'err': '檔案讀取失敗，請稍後再試'}, status=status.HTTP_502_BAD_GATEWAY)
    return response
