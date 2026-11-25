"""購物車：建立、加入、查看、修改、刪除"""

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from api.shipping_fee import vendor_pays_shipping
from api.models import Product, Cart, CartItem, CampaignProduct, User, Vendor
from api.auth_tokens import current_user_id
from api.product_options import active_options, option_image_url, selling_price
from ._shared import _has_active_campaign


## 建立購物車
@api_view(['POST'])
@permission_classes([AllowAny])
def create_cart(request):
    user_id = request.data.get('User_id')

    if not user_id:
        return Response(
            {'success': False, 'err': 'User_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 如果已有購物車就回傳現有的，不重複建立
    cart, created = Cart.objects.get_or_create(
    user=user,
    defaults={'status': 'active'}
    )

    return Response({
        'Cart_id': cart.cart_id,
        'User_id': cart.user.user_id,
        'Created_at': cart.created_at,
        'Updated_at': cart.updated_at,
        'status': cart.status,
    }, status=status.HTTP_200_OK)

# 加入購物車商品
@api_view(['POST'])
@permission_classes([AllowAny])
def add_cart_item(request):
    cart_id = request.data.get('Cart_id')
    product_id = request.data.get('Product_id')
    quantity = request.data.get('Quantity', 1)

    if not cart_id or not product_id:
        return Response(
            {'success': False, 'err': 'Cart_id、Product_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        cart = Cart.objects.get(cart_id=cart_id, user_id=current_user_id(request))
    except Cart.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        product = Product.objects.get(product_id=product_id, status='active')
    except Product.DoesNotExist:
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    if not _has_active_campaign(product_id):
        return Response(
            {'success': False, 'err': '商品不存在或已下架'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 有選項的商品（例如顏色）一定要選一個，同一個商品不同選項是不同的購物車品項。
    # 商品列表、我的最愛的「加入購物車」不開商品頁，帶 Auto_option 由這裡挑第一個有貨的選項
    option_id = request.data.get('Option_id')
    if not option_id and request.data.get('Auto_option'):
        option_id, option_err = _first_available_option_id(product, quantity)
        if option_err:
            return option_err
    option, option_err = _resolve_product_option(product, option_id)
    if option_err:
        return option_err

    unit_price = selling_price(product, option)
    subtotal = unit_price * quantity

    existing_item = CartItem.objects.filter(cart=cart, product=product, option=option).first()
    
    if existing_item:
        existing_item.quantity += quantity
        existing_item.subtotal = existing_item.unit_price * existing_item.quantity
        existing_item.save()
        item = existing_item
    else:
        item = CartItem.objects.create(
            cart=cart,
            product=product,
            option=option,
            quantity=quantity,
            unit_price=unit_price,
            subtotal=subtotal,
        )

    return Response({
    'Cart_item_id': item.cart_item_id,
    'Cart_id': item.cart.cart_id,
    'Product_id': item.product.product_id,
    'Option_id': option.option_id if option else None,
    'option_name': option.name if option else None,
    'quantity': item.quantity,
    'Unit_price': item.unit_price,
    'subtotal': item.subtotal,
    }, status=status.HTTP_201_CREATED)


def _first_available_option_id(product, quantity):
    """
    沒有指定選項時用的預設選項：依選項順序，第一個庫存夠的；都不夠就第一個還有貨的。
    沒有選項的商品回傳 (None, None)；全部選項都賣完回傳錯誤 Response。
    """
    options = active_options(product)
    if not options:
        return None, None
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        quantity = 1
    option = (next((o for o in options if o.stock >= quantity), None)
              or next((o for o in options if o.stock > 0), None))
    if option is None:
        return None, Response({'success': False, 'err': f'{product.product_name} 已售完'}, status=status.HTTP_400_BAD_REQUEST)
    return option.option_id, None


def _resolve_product_option(product, option_id):
    """
    下單／加入購物車時確認選的選項：有選項的商品一定要選、而且要是這個商品還在賣的選項；
    沒有選項的商品不能帶選項。回傳 (ProductOption 或 None, 錯誤 Response 或 None)。
    """
    options = active_options(product)
    if not options:
        if option_id:
            return None, Response({'success': False, 'err': '這個商品沒有選項'}, status=status.HTTP_400_BAD_REQUEST)
        return None, None
    if not option_id:
        return None, Response(
            {'success': False, 'err': f'請選擇{product.option_label or "商品選項"}'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    option = next((o for o in options if str(o.option_id) == str(option_id)), None)
    if not option:
        return None, Response(
            {'success': False, 'err': f'{product.product_name} 的這個選項已經沒有販售，請重新選擇'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return option, None


# 查看購物車
@api_view(['GET'])
@permission_classes([AllowAny])
def view_cart(request):
    user_id = request.query_params.get('User_id')
    cart_id = request.query_params.get('Cart_id', None)

    if not user_id:
        return Response(
            {'success': False, 'err': 'User_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    carts = Cart.objects.filter(user=user)
    if cart_id:
        carts = carts.filter(cart_id=cart_id)

    if not carts.exists():
        return Response({'Cart_id': None, 'items': []}, status=status.HTTP_200_OK)

    cart = carts.first()
    items = CartItem.objects.filter(cart=cart).select_related('product', 'option')

    vendor_ids = {item.product.vendor_id for item in items if item.product}
    vendors_by_id = {v.vendor_id: v for v in Vendor.objects.filter(vendor_id__in=vendor_ids)}
    vendor_name_by_id = {vendor_id: v.company_name for vendor_id, v in vendors_by_id.items()}

    # 一個商品只會綁一個活動：查出每個商品所屬活動的 status，
    # 購物車顯示「是否下架」時，商品本身 status 和活動 status 都要看，
    # 任一邊不是 active 就視為下架（不能再購買）。
    product_ids = [item.product.product_id for item in items if item.product]
    campaign_status_by_product_id = {
        cp.product_id: cp.campaign.status
        for cp in CampaignProduct.objects.filter(product_id__in=product_ids).select_related('campaign')
    }

    result_items = []
    for item in items:
        campaign_status = campaign_status_by_product_id.get(item.product.product_id)
        is_active = item.product.status == 'active' and (campaign_status is None or campaign_status == 'active')
        result_items.append({
            'Cart_item_id': item.cart_item_id,
            'Product_id': item.product.product_id,
            'product_name': item.product.product_name,
            # 選項有指定照片就顯示那張（例如粉色水壺），沒有用商品封面
            'image_url': option_image_url(item.product, item.option),
            'Unit_price': item.unit_price,
            'Quantity': item.quantity,
            'subtotal': item.subtotal,
            # 買多優惠看的是實際勾選要結帳的件數，所以交給前端依勾選換算；下單時後端再算一次
            'quantity_prices': item.product.quantity_prices or [],
            'Vendor_id': item.product.vendor_id,
            'Vendor_name': vendor_name_by_id.get(item.product.vendor_id, item.product.vendor_id),
            # 廠商付運費的話這家的商品消費者免運，結帳頁的運費依這個顯示（見 api/shipping_fee.py）
            'vendor_pays_shipping': vendor_pays_shipping(vendors_by_id.get(item.product.vendor_id)),
            # 選的商品選項（例如「藍色」）；選項被廠商拿掉就視為下架，要重新選
            'Option_id': item.option_id,
            'option_label': item.product.option_label,
            'option_label2': item.product.option_label2,
            'option_name': item.option.name if item.option else None,
            'stock': item.option.stock if item.option else item.product.stock,
            # 每筆訂單最少要買幾件，同商品不同選項合併計算；結帳頁依勾選的件數提醒
            'min_order_quantity': item.product.min_order_quantity,
            'product_status': (
                'active' if is_active and (not item.option or item.option.is_active) else 'inactive'
            ),
        })

    return Response({
        'Cart_id': cart.cart_id,
        'User_id': cart.user.user_id,
        'items': result_items,
    }, status=status.HTTP_200_OK)


# 修改購物車商品數量
@api_view(['PATCH'])
@permission_classes([AllowAny])
def update_cart_item(request):
    cart_item_id = request.data.get('Cart_item_id')
    quantity = request.data.get('Quantity') or request.data.get('quantity')

    if not cart_item_id or not quantity:
        return Response(
            {'success': False, 'err': 'Cart_item_id、Quantity 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        item = CartItem.objects.get(cart_item_id=cart_item_id, cart__user_id=current_user_id(request))
    except CartItem.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    item.quantity = quantity
    item.subtotal = item.unit_price * quantity
    item.save()

    return Response({
        'Cart_item_id': item.cart_item_id,
        'quantity': item.quantity,
        'Unit_price': item.unit_price,
        'subtotal': item.subtotal,
    }, status=status.HTTP_200_OK)


# 刪除購物車商品
@api_view(['DELETE'])
@permission_classes([AllowAny])
def delete_cart_item(request):
    cart_item_id = request.data.get('Cart_item_id')

    if not cart_item_id:
        return Response(
            {'success': False, 'err': 'Cart_item_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        item = CartItem.objects.get(cart_item_id=cart_item_id, cart__user_id=current_user_id(request))
    except CartItem.DoesNotExist:
        return Response(
            {'success': False, 'err': '購物車商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    cart_id = item.cart.cart_id
    product_id = item.product.product_id
    item.delete()

    return Response({
        'Cart_item_id': cart_item_id,
        'Cart_id': cart_id,
        'Product_id': product_id,
    }, status=status.HTTP_200_OK)
