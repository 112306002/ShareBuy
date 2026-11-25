"""收藏清單：加入、查看、刪除"""

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from api.models import Product, Wishlist, CampaignProduct, User


# ── 加入收藏清單 ──
@api_view(['POST'])
@permission_classes([AllowAny])
def add_wishlist(request):
    user_id = request.data.get('User_id')
    product_id = request.data.get('Product_id')

    if not user_id or not product_id:
        return Response(
            {'success': False, 'err': 'User_id 和 Product_id 為必填'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        user = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return Response(
            {'success': False, 'err': '使用者不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        product = Product.objects.get(product_id=product_id)
    except Product.DoesNotExist:
        return Response(
            {'success': False, 'err': '商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    # 用 get_or_create 避免重複點擊加入收藏時，同一個商品被建立多筆重複紀錄
    wishlist, _ = Wishlist.objects.get_or_create(
        user=user,
        product=product,
    )

    return Response({
        'Wishlist_id': wishlist.wishlist_id,
        'User_id': wishlist.user.user_id,
        'Product_id': wishlist.product.product_id,
    }, status=status.HTTP_201_CREATED)


# ── 查看收藏清單 ──
@api_view(['GET'])
@permission_classes([AllowAny])
def view_wishlist(request):
    user_id = request.query_params.get('User_id') or request.query_params.get('user_id')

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

    wishlists = Wishlist.objects.filter(user=user).select_related('product')

    # 一個商品只會綁一個活動：查出每個商品所屬活動的 status，
    # 收藏頁面顯示「是否下架」時，商品本身 status 和活動 status 都要看，
    # 任一邊不是 active 就視為下架。
    product_ids = [w.product.product_id for w in wishlists if w.product]
    campaign_status_by_product_id = {
        cp.product_id: cp.campaign.status
        for cp in CampaignProduct.objects.filter(product_id__in=product_ids).select_related('campaign')
    }

    result = []
    for w in wishlists:
        campaign_status = campaign_status_by_product_id.get(w.product.product_id)
        is_active = w.product.status == 'active' and (campaign_status is None or campaign_status == 'active')
        result.append({
            'Wishlist_id': w.wishlist_id,
            'User_id': w.user.user_id,
            'Product_id': w.product.product_id,
            'product_name': w.product.product_name,
            'price': w.product.discounted_price or w.product.price,
            'image_url': w.product.image_url,
            'stock': w.product.stock,
            'option_label': w.product.option_label,
            'option_label2': w.product.option_label2,
            # 收藏頁直接加入購物車時一次加入最低件數
            'min_order_quantity': w.product.min_order_quantity,
            'product_status': 'active' if is_active else 'inactive',
        })

    return Response(result, status=status.HTTP_200_OK)


# ── 刪除收藏商品 ──
@api_view(['DELETE'])
@permission_classes([AllowAny])
def delete_wishlist(request):
    wishlist_id = request.data.get('Wishlist_id')
    user_id = request.data.get('User_id')
    product_id = request.data.get('Product_id')

    if wishlist_id:
        matches = Wishlist.objects.filter(wishlist_id=wishlist_id)
    elif user_id and product_id:
        # 前端實際上都是用 User_id + Product_id 呼叫這支 API（沒有先查出 Wishlist_id）
        matches = Wishlist.objects.filter(user_id=user_id, product_id=product_id)
    else:
        return Response(
            {'success': False, 'err': '需提供 Wishlist_id，或 User_id 和 Product_id'},
            status=status.HTTP_400_BAD_REQUEST
        )

    wishlist = matches.select_related('user', 'product').first()

    if not wishlist:
        return Response(
            {'success': False, 'err': '收藏商品不存在'},
            status=status.HTTP_404_NOT_FOUND
        )

    result_wishlist_id = wishlist.wishlist_id
    result_user_id = wishlist.user.user_id
    result_product_id = wishlist.product.product_id
    wishlist.delete()

    return Response({
        'Wishlist_id': result_wishlist_id,
        'User_id': result_user_id,
        'Product_id': result_product_id,
    }, status=status.HTTP_200_OK)
