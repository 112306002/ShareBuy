"""KOC 收益：累計收益、收益紀錄、撥款紀錄"""

from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from api.koc_commission import earnings_rate_breakdown, format_commission_rate
from api.models import User, KOC, KocWallet, Earnings, Payouts
from ..constants import (
    EARNINGS_STATUS_CODE_MAP,
)
from .tax_forms import _get_pending_inspection_amount, _get_unapproved_declared_amount, _get_undeclared_amount



#獲取我的收益統計
@api_view(['GET'])
@permission_classes([AllowAny])
def get_revenue_total(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.select_related('wallet').get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # KocWallet.balance_available 是「訂單完成後直接入帳」的總額，不分申報進度。
    # 這裡再依鑑賞期／申報/審核狀態拆成四類給前端分開顯示，避免 KOC 以為錢隨時都能領：
    #   鑑賞期內：訂單已完成、分潤已入帳，但對應訂單還在鑑賞期（送達起算
    #             RETURN_REQUEST_WINDOW_DAYS 天）內，還有被退貨收回的風險，不能申報
    #   未申報金額：已過鑑賞期、還沒掛到任何勞報單上，可以申報
    #   已申報待確認：掛了勞報單，但那張單還沒審核通過
    #   確定撥款金額：掛的勞報單已審核通過，真正可以申請提領的部分
    try:
        wallet = koc.wallet  # KocWallet 的 related_name='wallet'
        total_balance = wallet.balance_available
    except KocWallet.DoesNotExist:
        total_balance = 0

    pending_inspection_amount = _get_pending_inspection_amount(koc)
    undeclared_amount = _get_undeclared_amount(koc)
    unapproved_amount = _get_unapproved_declared_amount(koc)
    confirmed_amount = max(
        0, total_balance - pending_inspection_amount - undeclared_amount - unapproved_amount
    )

    return Response({
        "success": True,
        "err": "",
        "pending_inspection_amount": pending_inspection_amount,
        "undeclared_amount": undeclared_amount,
        "unapproved_amount": unapproved_amount,
        "confirmed_amount": confirmed_amount,
    }, status=http_status.HTTP_200_OK)


# 舊 API 相容端點。
# 撥款改由平台每兩週統一批次處理（見 platform.admin_generate_koc_payouts）：
# KOC 不需要，也不能再自行申請提領，只要把分潤申報到勞務報酬單、等平台審核
# 通過即可，審核通過的分潤會在下次撥款作業時由平台主動撥付。
@api_view(['POST'])
@permission_classes([AllowAny])
def request_payout(request):
    return Response({
        "success": False,
        "err": (
            "撥款採平台統一批次處理，KOC 不需自行申請提領；"
            "請完成勞務報酬單申報，待平台審核通過後，將於下次撥款作業自動撥付。"
        )
    }, status=http_status.HTTP_410_GONE)

# 獲取收益明細
@api_view(['GET'])
@permission_classes([AllowAny])
def get_revenue_history(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 只撈 withdrawable 跟 transferred，不包含 pending
    earnings = Earnings.objects.filter(
        user=user,
        status__in=['withdrawable', 'transferred']
    ).select_related('kocmission__application__campaign').order_by('-earnings_id')

    earnings = list(earnings)
    breakdowns = earnings_rate_breakdown(earnings)

    result = []
    for earning in earnings:
        result.append({
            "amount": earning.amount,
            # 分潤比例：金額 ÷ 基礎換算的實際比例（累進制跨層時是兩層中間的數字）；
            # 前端優先顯示 commission_breakdown，拿不到級距時才顯示這個。
            # 舊資料沒有記錄分潤率，是固定 5% 時期建立的
            "commission_rate": (
                format_commission_rate(earning.commission_rate)
                if earning.commission_rate is not None else "5"
            ),
            # 這筆實際套用的級距：[{rate, quantity}]，以及佔當月第幾件到第幾件
            "commission_breakdown": breakdowns.get(earning.earnings_id),
            "KOCMission_id": str(earning.kocmission.kocmission_id) if earning.kocmission else None,
            "campaign_name": earning.kocmission.application.campaign.name if earning.kocmission else None,
            "status": EARNINGS_STATUS_CODE_MAP[earning.status],
        })

    return Response({
        "success": True,
        "err": "",
        "history": result
    }, status=http_status.HTTP_200_OK)

# 獲取撥款紀錄：每一筆申請提領的實付金額、目前狀態。
@api_view(['GET'])
@permission_classes([AllowAny])
def get_payout_records(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        user = User.objects.get(pk=user_id)
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    payouts = Payouts.objects.filter(koc=user).order_by('-payout_id')

    result = [{
        "payout_id": p.payout_id,
        "amount": p.amount,
        "payout_date": p.payout_date,
        "status": p.status,
    } for p in payouts]

    return Response({
        "success": True,
        "err": "",
        "payouts": result,
    }, status=http_status.HTTP_200_OK)
