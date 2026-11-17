"""結帳：驗證優惠碼、訪客資料、運費、建立訂單"""
from decimal import Decimal, ROUND_HALF_UP
import re

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction
from api.models import Product, CouponNew, Guest, Order, OrderItem, CampaignProduct, Address, ShipmentInfo, Vendor
from api.shipping_fee import order_shipping
from ..constants import StockShortageError, find_stock_shortage, deduct_stock_for_lines
from api.auth_tokens import current_user_id
from api.coupon_usage import COUPON_ALREADY_USED_ERROR, has_used_coupon
from api.promo_codes import canonical_promotion_code
from api.min_order_quantity import min_quantity_shortfalls
from api.product_options import quantity_unit_price
from ._shared import _apply_fixed_discount, _is_campaign_promo_expired, _is_own_koc_coupon
from .cart import _resolve_product_option


# ── 驗證優惠碼 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def verify_coupon(request):
    response = _verify_coupon(request)
    # 結帳頁從推廣連結自動帶入優惠碼失敗時，畫面上不顯示錯誤；
    # 把被拒絕的原因印到 log，排查時才知道是哪一種情況
    if response.status_code >= 400:
        print(
            f"優惠碼驗證未通過：code={request.data.get('Promotion_code')} "
            f"user={request.data.get('User_id')} 原因={response.data.get('err')}"
        )
    return response


def _verify_coupon(request):
    promotion_code = canonical_promotion_code(request.data.get('Promotion_code'))
    user_id = request.data.get('User_id')

    if not promotion_code:
        return Response(
            {'success': False, 'err': 'Promotion_code 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        coupon = (
            CouponNew.objects
            .select_related(
                'kocmission__koc__user',
                'kocmission__application__campaign'
            )
            .get(promotion_code=promotion_code)
        )
    except CouponNew.DoesNotExist:
        return Response(
            {'success': False, 'err': '優惠碼不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    if coupon.status != 'active':
        return Response(
            {'success': False, 'err': '優惠碼未啟用或已失效'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 第一層：輸入優惠碼時就擋掉 KOC 自己的推廣碼。
    if _is_own_koc_coupon(coupon, user_id):
        return Response(
            {'success': False, 'err': '不可使用自己的推廣優惠碼'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if user_id and has_used_coupon(user_id, promotion_code):
        return Response(
            {'success': False, 'err': COUPON_ALREADY_USED_ERROR},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        campaign = coupon.kocmission.application.campaign
    except Exception:
        return Response(
            {'success': False, 'err': '優惠碼未綁定任何活動'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if _is_campaign_promo_expired(campaign):
        # lazy write：讀到才順便把狀態寫回，不用額外排程
        coupon.status = 'expired'
        coupon.save(update_fields=['status'])
        return Response(
            {'success': False, 'err': '優惠碼已過期'},
            status=status.HTTP_400_BAD_REQUEST
        )

    campaign_products = CampaignProduct.objects.filter(campaign=campaign).select_related('product')

    if not campaign_products:
        return Response(
            {'success': False, 'err': '此優惠碼沒有適用的商品'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # 折扣規則是每個商品各自在 CampaignProduct 裡的 discount_type/discount_value，
    # 不是 coupon 本身的欄位；promotion_code 只是啟用這個活動折扣的開關。
    product_discounts = [
        {
            'product_id': cp.product.product_id,
            'discount_type': cp.discount_type,
            'discount_value': float(cp.discount_value),
        }
        for cp in campaign_products
    ]

    return Response({
        'Coupon_id': coupon.coupon_id,
        'Promotion_code': coupon.promotion_code,
        'Campaign_id': str(campaign.campaign_id),
        'Campaign_name': campaign.name,
        'applicable_product_ids': [pd['product_id'] for pd in product_discounts],
        'product_discounts': product_discounts,
    }, status=status.HTTP_200_OK)


# ── 建立訪客資料 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def create_guest(request):
    order_id = request.data.get('Order_id')

    if not order_id:
        return Response(
            {'success': False, 'err': 'Order_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        order = Order.objects.get(order_id=order_id, user_id=current_user_id(request))
    except Order.DoesNotExist:
        return Response(
            {'success': False, 'err': '訂單不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    guest = Guest.objects.create(order_id=order)

    return Response({
        'Guest_id': guest.guest_id,
        'Order_id': guest.order_id.order_id,
    }, status=status.HTTP_201_CREATED)


# 運費也是後端自己算，不採信前端傳的金額，理由同下面「後端重新計算金額」；
# 金額和「廠商付運費就免運」的規則見 api/shipping_fee.py


# ── 建立訂單 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def create_order(request):
    user_id = request.data.get('User_id', None)
    promotion_code = canonical_promotion_code(request.data.get('Promotion_code')) or None
    items_data = request.data.get('items') or []

    # ============================
    # 收件資訊
    # ============================
    recipient_name = request.data.get('recipient')
    recipient_phone = request.data.get('recipient_phone')
    recipient_address = request.data.get('recipient_address')

    recipient_postal_code = (
        request.data.get('recipient_postal_code')
        or request.data.get('postal_code')
        or ''
    )
    recipient_city = (
        request.data.get('recipient_city')
        or request.data.get('city')
        or ''
    )
    recipient_district = (
        request.data.get('recipient_district')
        or request.data.get('district')
        or ''
    )

    # ============================
    # 配送資訊
    # ============================
    shipping_method = request.data.get('shipping_method', 'home')
    logistics_type = request.data.get('logistics_type')
    logistics_sub_type = request.data.get('logistics_sub_type')

    store_id = request.data.get('store_id')
    store_name = request.data.get('store_name')
    store_address = request.data.get('store_address')

    # ============================
    # 基本驗證
    # ============================
    if not user_id:
        return Response(
            {
                'success': False,
                'err': 'User_id 為必填，需登入會員才能下單'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    if not items_data:
        return Response(
            {
                'success': False,
                'err': 'items 為必填，訂單至少需要一項商品'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 收件人姓名驗證
    # 綠界物流限制：
    # 中文 2～5 個字；英文 4～10 個字元。
    # 前端會先驗證一次，後端仍需再驗證，避免繞過前端直接送 API。
    # ============================
    recipient_name = (recipient_name or '').strip()

    if not recipient_name:
        return Response(
            {
                'success': False,
                'err': '收件人姓名為必填'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    is_chinese_name = bool(
        re.fullmatch(r'[\u4e00-\u9fff]{2,5}', recipient_name)
    )

    is_english_name = bool(
        re.fullmatch(r'[A-Za-z]+(?: [A-Za-z]+)*', recipient_name)
    ) and 4 <= len(recipient_name) <= 10

    if not is_chinese_name and not is_english_name:
        return Response(
            {
                'success': False,
                'err': '收件人姓名格式不正確：中文請輸入 2～5 個字，英文請輸入 4～10 個字元'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 配送方式驗證
    # ============================
    if shipping_method not in ('home', 'cvs'):
        return Response(
            {
                'success': False,
                'err': 'shipping_method 必須為 home 或 cvs'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # 宅配需要地址
    if shipping_method == 'home':
        if not recipient_address:
            return Response(
                {
                    'success': False,
                    'err': '宅配必須提供配送地址'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 後端統一配送類型
        logistics_type = 'HOME'

        if not logistics_sub_type:
            logistics_sub_type = 'TCAT'

    # 超商取貨需要門市資訊
    elif shipping_method == 'cvs':
        if not store_id:
            return Response(
                {
                    'success': False,
                    'err': '超商取貨必須選擇取貨門市'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        logistics_type = 'CVS'

        if not logistics_sub_type:
            logistics_sub_type = 'UNIMARTC2C'

        # 刷卡訂單累積未取貨達門檻，暫停超商取貨（見 api/unclaimed_packages.py）
        from api.unclaimed_packages import cvs_pickup_block_message
        block_message = cvs_pickup_block_message(current_user_id(request) or user_id)
        if block_message:
            return Response({'success': False, 'err': block_message}, status=status.HTTP_403_FORBIDDEN)

    # ============================
    # 商品資料
    # ============================
    product_ids = [
        item.get('Product_id')
        for item in items_data
    ]

    products_by_id = {
        p.product_id: p
        for p in Product.objects.prefetch_related('options').filter(
            product_id__in=product_ids
        )
    }

    # 組合商品要展開成組成商品再檢查一次總量（見 constants.find_stock_shortage）
    stock_lines = []

    for item in items_data:
        product_id = item.get('Product_id')

        try:
            quantity = int(
                item.get('Quantity') or 1
            )
        except (TypeError, ValueError):
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 的數量格式錯誤'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if quantity <= 0:
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 的數量必須大於 0'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        product = products_by_id.get(
            product_id
        )

        if not product:
            return Response(
                {
                    'success': False,
                    'err': f'商品 {product_id} 不存在'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 有選項的商品（例如顏色）要帶 Option_id，庫存看選項自己的

        option, option_err = _resolve_product_option(product, item.get('Option_id'))

        if option_err:

            return option_err

        available = option.stock if option else product.stock

        if available < quantity:

            return Response(

                {

                    'success': False,

                    'err': f'{product.product_name}{f"（{option.name}）" if option else ""} 庫存不足'

                },

                status=status.HTTP_400_BAD_REQUEST

            )

        stock_lines.append((product, quantity, option.option_id if option else None))

        item['_option'] = option

    # 每筆訂單的最低購買數量：同一個商品不同選項合併計算（見 api/min_order_quantity.py）
    below_minimum = min_quantity_shortfalls([(product, quantity) for product, quantity, _ in stock_lines])

    if below_minimum:
        return Response(
            {
                'success': False,
                'err': '、'.join(below_minimum)
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # 單項都夠，但「組合 + 組合裡的單品」一起買時，組成商品的總需求可能超過庫存
    shortages = find_stock_shortage(stock_lines)

    if shortages:
        return Response(
            {
                'success': False,
                'err': f'{"、".join(shortages)} 庫存不足'
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ============================
    # 後端重新計算金額
    # ============================
    line_items = []

    # 買多優惠：同一筆訂單同商品不同選項的件數合計
    total_quantity_by_product = {}

    for item in items_data:
        product_id = item.get('Product_id')
        total_quantity_by_product[product_id] = (
            total_quantity_by_product.get(product_id, 0)
            + int(item.get('Quantity') or 1)
        )

    for item in items_data:
        product_id = item.get('Product_id')
        quantity = int(
            item.get('Quantity') or 1
        )

        product = products_by_id[
            product_id
        ]

        # 選項有自己的售價就用選項的，達到買多優惠件數就用級距的單價（見 product_options）
        unit_price = Decimal(
            quantity_unit_price(product, total_quantity_by_product[product_id], item.get('_option'))
        )

        base_subtotal = (
            unit_price * quantity
        )

        line_items.append({
            'product': product,
            'option': item.get('_option'),
            'quantity': quantity,
            'unit_price': unit_price,
            'base_subtotal': base_subtotal,
            'eligible': False,
            'final_subtotal': base_subtotal,
        })

    # ============================
    # 優惠碼
    # ============================
    if promotion_code:
        coupon = (
            CouponNew.objects
            .select_related(
                'kocmission__koc__user',
                'kocmission__application__campaign'
            )
            .filter(
                promotion_code=promotion_code
            )
            .first()
        )

        if not coupon:
            return Response(
                {
                    'success': False,
                    'err': '優惠碼不存在'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if coupon.status != 'active':
            return Response(
                {
                    'success': False,
                    'err': '優惠碼未啟用或已失效'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 第二層：即使繞過 verify_coupon 直接打 create_order，
        # 也禁止 KOC 用自己的優惠碼建立訂單。
        if _is_own_koc_coupon(coupon, user_id):
            return Response(
                {
                    'success': False,
                    'err': '不可使用自己的推廣優惠碼'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 第二層：即使繞過 verify_coupon 也不能重複使用
        if has_used_coupon(user_id, promotion_code):
            return Response(
                {
                    'success': False,
                    'err': COUPON_ALREADY_USED_ERROR
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            campaign = (
                coupon
                .kocmission
                .application
                .campaign
            )
        except Exception:
            return Response(
                {
                    'success': False,
                    'err': '優惠碼未綁定任何活動'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if _is_campaign_promo_expired(
            campaign
        ):
            coupon.status = 'expired'

            coupon.save(
                update_fields=['status']
            )

            return Response(
                {
                    'success': False,
                    'err': '優惠碼已過期'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        campaign_products_by_product_id = {
            cp.product_id: cp
            for cp in CampaignProduct.objects.filter(
                campaign=campaign
            )
        }

        fixed_discount_lines = {}

        for line in line_items:
            campaign_product = (
                campaign_products_by_product_id.get(
                    line['product'].product_id
                )
            )

            # 商品不屬於活動
            if not campaign_product:
                continue

            line['eligible'] = True

            discount_value = (
                campaign_product.discount_value
            )

            if (
                campaign_product.discount_type
                == 'percentage'
            ):
                discounted = (
                    line['base_subtotal']
                    * (
                        Decimal('1')
                        - discount_value
                        / Decimal('100')
                    )
                )

            else:
                fixed_discount_lines.setdefault(
                    campaign_product.product_id,
                    (discount_value, [])
                )[1].append(line)
                continue

            line['final_subtotal'] = max(
                discounted,
                Decimal('0')
            ).quantize(
                Decimal('1'),
                rounding=ROUND_HALF_UP
            )

        for discount_value, lines in fixed_discount_lines.values():
            _apply_fixed_discount(lines, discount_value)

    items_total = sum(
        (
            line['final_subtotal']
            for line in line_items
        ),
        Decimal('0')
    ).quantize(
        Decimal('1'),
        rounding=ROUND_HALF_UP
    )

    # 運費由誰付是廠商的設定：廠商付的話消費者免運（見 api/shipping_fee.py）
    order_vendors = Vendor.objects.filter(vendor_id__in={line['product'].vendor_id for line in line_items})
    shipping_fee, shipping_fee_payer = order_shipping(list(order_vendors), shipping_method)

    total_amount = items_total + shipping_fee

    # ============================
    # 建立訂單
    # ============================
    with transaction.atomic():

        # 先鎖住商品扣庫存（組合商品展開扣組成商品，並更新組合的可售組數）：
        # 上面的庫存檢查沒有上鎖，同時搶最後幾件時這裡才是準的；不夠就在建立任何資料前擋下
        try:
            deduct_stock_for_lines([
                (line['product'], line['quantity'], line['option'].option_id if line['option'] else None)
                for line in line_items
            ])
        except StockShortageError as e:
            return Response(
                {
                    'success': False,
                    'err': f'{e} 庫存不足'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # --------------------------
        # Address
        # --------------------------
        address = None

        if (
            recipient_name
            or recipient_phone
            or recipient_address
        ):
            address = Address.objects.create(
                user_id=user_id,
                recipient_name=(
                    recipient_name or ''
                ),
                phone=(
                    recipient_phone or ''
                ),

                # 宅配才寫真正配送地址
                # 超商取貨這裡不需要塞門市地址
                city=(
                    recipient_city
                    if shipping_method == 'home'
                    else ''
                ),
                district=(
                    recipient_district
                    if shipping_method == 'home'
                    else ''
                ),
                detail_address=(
                    recipient_address
                    if shipping_method == 'home'
                    else ''
                ),
                postal_code=(
                    recipient_postal_code
                    if shipping_method == 'home'
                    else ''
                ),
            )

        # --------------------------
        # Order
        # --------------------------
        order = Order.objects.create(
            user_id=user_id,
            promotion_code=(
                promotion_code or ''
            ),
            total_amount=total_amount,
            shipping_fee=shipping_fee,
            shipping_fee_payer=shipping_fee_payer,
            order_status='pending',
            payment_status='unpaid',
            shipping_status='unshipped',
            address=address,
        )

        # --------------------------
        # ShipmentInfo
        # --------------------------
        shipment = ShipmentInfo.objects.create(
            order=order,

            provider='ecpay',

            logistics_type=(
                logistics_type
            ),

            logistics_sub_type=(
                logistics_sub_type
            ),

            store_id=(
                store_id
                if shipping_method == 'cvs'
                else None
            ),

            store_name=(
                store_name
                if shipping_method == 'cvs'
                else None
            ),

            store_address=(
                store_address
                if shipping_method == 'cvs'
                else None
            ),

            # 還沒有真正呼叫綠界建立物流單，
            # 所以現在先不會有物流編號
            merchant_trade_no=None,
            ecpay_logistics_id=None,

            shipping_status='pending',
        )

        # --------------------------
        # OrderItem
        # --------------------------
        created_items = []

        for line in line_items:
            product = line['product']

            order_item = (
                OrderItem.objects.create(
                    order=order,
                    product=product,
                    quantity=line[
                        'quantity'
                    ],
                    unit_price=line[
                        'unit_price'
                    ],
                    subtotal=line[
                        'final_subtotal'
                    ],
                    option=line['option'],
                    option_name=line['option'].name if line['option'] else None,
                )
            )

            created_items.append(
                order_item
            )

    # ============================
    # Response
    # ============================
    return Response(
        {
            'success': True,

            'orderId': str(
                order.order_id
            ),

            'orderStatus':
                order.order_status,

            'paymentStatus':
                order.payment_status,

            'shippingStatus':
                order.shipping_status,

            'totalAmount':
                float(
                    order.total_amount
                ),

            'shippingFee':
                float(
                    order.shipping_fee
                ),

            'itemCount':
                len(created_items),

            'shipment': {
                'shipmentId':
                    shipment.shipment_id,

                'provider':
                    shipment.provider,

                'logisticsType':
                    shipment.logistics_type,

                'logisticsSubType':
                    shipment.logistics_sub_type,

                'storeId':
                    shipment.store_id,

                'storeName':
                    shipment.store_name,

                'storeAddress':
                    shipment.store_address,

                'shippingStatus':
                    shipment.shipping_status,
            },
        },
        status=status.HTTP_201_CREATED
    )
