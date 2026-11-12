"""消費者與金流紀錄：消費者列表、消費者訂單、付款與錢包交易紀錄"""


from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    User,
    Order,
    Transactions,
)

from payments.services import pick_relevant_payment
from ._roles import FINANCE_ADMIN_ROLES, REVIEW_ADMIN_ROLES, admin_role_required, require_admin_role



# ── 查看一般使用者列表 ──
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_consumers(request):
    user_id = request.query_params.get('User_id', None)
    role = request.query_params.get('Role', None)
    email = request.query_params.get('Email', None)

    users = User.objects.all()

    if user_id:
        users = users.filter(user_id=user_id)
    if role is not None:
        users = users.filter(role=str(role))
    if email:
        users = users.filter(email=email)

    result = []
    for u in users:
        result.append({
            'User_id': u.user_id,
            'Role': u.role,
            'Name': u.name,
            'Email': u.email,
            'Phone': u.phone,
            'Created_At': u.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看使用者訂單資料 ──
@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def get_consumer_orders(request):
    user_id = request.query_params.get('User_id', None)
    order_id = request.query_params.get('Order_id', None)
    payment_status = request.query_params.get('payment_status', None)

    orders = Order.objects.all()

    if user_id:
        orders = orders.filter(user_id=user_id)
    if order_id:
        orders = orders.filter(order_id=order_id)
    if payment_status:
        orders = orders.filter(payment_status=payment_status)

    result = []
    for o in orders:
        result.append({
            'Order_id': str(o.order_id),
            'User_id': o.user_id,
            'Guest_id': o.guest_id,
            'Promotion_code': o.promotion_code,
            'total_amount': float(o.total_amount),
            'order_status': o.order_status,
            'payment_status': o.payment_status,
            'shipping_status': o.shipping_status,
            'Address_id': o.address_id,
            'created_at': o.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看訂單與付款資料 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def get_payments(request):
    """
    改成直接從 Order + PaymentTransaction 組資料，不再讀舊版 Payment model。
    基準從「有 Payment 紀錄的訂單」變成「全部訂單」——包含還沒付款的，
    這樣後台才看得到卡在待付款狀態的訂單，用 payment_status=unpaid 篩選即可排除。
    走綠界的訂單用 PaymentTransaction 補上付款方式/交易編號；
    走舊版轉帳/貨到付款流程的訂單沒有 PaymentTransaction，退回顯示 Order.payment_status，
    付款方式留空——那條舊流程唯一記錄「轉帳」/「貨到付款」字樣的地方(Payment.payment_method)
    現在沒讀了，這個資訊目前無法從 Order/PaymentTransaction 還原。
    """
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    order_id = request.query_params.get('Order_id', None)
    payment_transaction_id = request.query_params.get('Payment_id', None)
    payment_status = request.query_params.get('payment_status', None)

    # prefetch_related 一次撈完全部訂單的 PaymentTransaction，避免對每筆訂單各查一次（N+1）
    orders = Order.objects.all().prefetch_related('payment_transactions')

    if order_id:
        orders = orders.filter(order_id=order_id)
    if payment_status:
        orders = orders.filter(payment_status=payment_status)
    if payment_transaction_id:
        orders = orders.filter(payment_transactions__payment_transaction_id=payment_transaction_id)

    result = []
    for o in orders:
        payment_tx = pick_relevant_payment(o.payment_transactions.all())

        result.append({
            'Order_id': str(o.order_id),
            'User_id': o.user_id,
            'Guest_id': o.guest_id,
            'Promotion_code': o.promotion_code,
            'total_amount': float(o.total_amount),
            'order_status': o.order_status,
            'payment_status': payment_tx.status if payment_tx else o.payment_status,
            'shipping_status': o.shipping_status,
            'Address_id': o.address_id,
            'created_at': o.created_at,
            'Payment_id': payment_tx.payment_transaction_id if payment_tx else None,
            'payment_method': '信用卡' if payment_tx else None,
            'transaction_id': payment_tx.ecpay_trade_no if payment_tx else None,
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 查看交易紀錄 ──
# 修正：原本這裡讀的是 t.wallets_id，但 Transactions 已經改成 koc_wallet /
# vendor_wallet 兩個各自獨立的外鍵（多型設計，見 models.py 裡的說明），沒有
# 叫 wallets_id 的欄位，原本的寫法會直接噴 AttributeError，是壞的。
# 改成用 koc_wallet / vendor_wallet 哪個有值來判斷這筆交易屬於哪種錢包，
# 順便把持有人名稱帶出來，後台列表才看得出這筆錢是誰的。
@api_view(['GET'])
@permission_classes([AllowAny])
def get_transactions(request):
    _admin_obj, err = require_admin_role(request, FINANCE_ADMIN_ROLES, source='query')
    if err:
        return err

    transaction_id = request.query_params.get('Transaction_ID', None)
    wallet_type = request.query_params.get('Wallet_type', None)  # 'koc' 或 'vendor'，選填
    wallets_id = request.query_params.get('Wallets_id', None)
    reference_type = request.query_params.get('Reference_type', None)

    transactions = (
        Transactions.objects
        .select_related('koc_wallet__koc__user', 'vendor_wallet__vendor')
        .order_by('-created_at')
    )

    if transaction_id:
        transactions = transactions.filter(transaction_id=transaction_id)
    if reference_type:
        transactions = transactions.filter(reference_type=reference_type)

    if wallet_type == 'koc':
        transactions = transactions.filter(koc_wallet__isnull=False)
        if wallets_id:
            transactions = transactions.filter(koc_wallet_id=wallets_id)
    elif wallet_type == 'vendor':
        transactions = transactions.filter(vendor_wallet__isnull=False)
        if wallets_id:
            transactions = transactions.filter(vendor_wallet_id=wallets_id)

    result = []
    for t in transactions:
        if t.koc_wallet_id:
            owner_type = 'koc'
            owner_wallet_id = t.koc_wallet_id
            owner_id = t.koc_wallet.koc_id
            owner_name = (
                t.koc_wallet.koc.user.display_name
                or t.koc_wallet.koc.user.name
            ) if t.koc_wallet.koc and t.koc_wallet.koc.user else t.koc_wallet.koc_id
        else:
            owner_type = 'vendor'
            owner_wallet_id = t.vendor_wallet_id
            owner_id = t.vendor_wallet.vendor_id
            owner_name = t.vendor_wallet.vendor.company_name if t.vendor_wallet.vendor else t.vendor_wallet.vendor_id

        result.append({
            'Transaction_ID': t.transaction_id,
            'Wallet_type': owner_type,
            'Wallets_id': owner_wallet_id,
            'Owner_id': owner_id,
            'Owner_name': owner_name,
            'Type': t.type,
            'Amount': t.amount,
            'Gross_amount': t.gross_amount,
            'Fee_amount': t.fee_amount,
            'Platform_fee_display': t.platform_fee_display,
            'Koc_commission_fee_display': t.koc_commission_fee_display,
            'Reference_type': t.reference_type,
            'Reference_id': t.reference_id,
            'created_at': t.created_at,
        })

    return Response(result, status=status.HTTP_200_OK)
