"""接案申請：可申請的活動、申請條款與送出申請、申請紀錄、撤回申請"""

from django.utils import timezone
from django.db import transaction
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from api.koc_commission import campaign_commission_summary
from api.error_messages import internal_error_message
from api.models import OrderItem, Campaigns, CampaignProduct, Application, KOC, CouponNew, MissionApplyTermsConsent
from ..constants import (
    APPLICATION_STATUS_REVERSE_MAP,
    APPLICATION_STATUS_CODE_MAP,
    COUPON_STATUS_CODE_MAP,
    sync_expired_koc_suspensions,
    MISSION_APPLY_TERMS,
    MISSION_APPLY_TERMS_ACKS,
    MISSION_APPLY_TERMS_HASH,
    MISSION_APPLY_TERMS_PREAMBLE,
    MISSION_APPLY_TERMS_SUMMARY,
    MISSION_APPLY_TERMS_TITLE,
    MISSION_APPLY_TERMS_VERSION,
)



# 獲取可申請代言列表    
@api_view(['GET'])
@permission_classes([AllowAny])
def get_available_campaign_list(request):
    user_id = request.query_params.get('user_id')
    
    if not user_id:
        return Response({
            "success": False,
            "err": "缺少必要參數: user_id",
            "campaigns": []
        }, status=400)
        
    try:
        # 🔥 優化 1：一次性找出這個 user 已經申請過的 campaign_id 列表
        applied_campaign_ids = set(
            Application.objects.filter(koc__user__user_id=user_id)
            .values_list('campaign_id', flat=True)
        )

        # 2. 撈出已完成的訂單項目，最新下單的排前面
        completed_orders = OrderItem.objects.filter(
            order__user_id=user_id,
            order__order_status='completed'
        ).order_by('-order__created_at')

        # 收集所有的 product_id 並建立 product_id 到 order_id 的對照表；
        # 同一個商品買過好幾次時用最新那筆訂單，product_rank 記商品在下單時間上的先後
        product_order_map = {}
        product_rank = {}
        for item in completed_orders:
            if item.product_id not in product_order_map:
                product_order_map[item.product_id] = str(item.order_id)
                product_rank[item.product_id] = len(product_rank)

        product_ids = list(product_order_map.keys())

        if not product_ids:
            return Response({
                "success": True,
                "err": "",
                "campaigns": []
            })

        # 🔥 優化 2：在迴圈外一次性向印度 DB 撈出所有相關活動（對 DB 只發送 1 次 SQL）
        # 活動要「進行中」才能申請：狀態是 active，而且現在時間要落在 start_date ~ end_date 之間，
        # 不然任務期限已經過期的活動也會一直出現在可申請清單裡
        now = timezone.now()
        campaign_products = CampaignProduct.objects.filter(
            product_id__in=product_ids,
            campaign__status='active',
            campaign__start_date__lte=now,
            campaign__end_date__gte=now,
        ).select_related('campaign', 'product')

        campaigns_data = []
        seen_campaign_ids = set()

        # 🔥 優化 3：在記憶體中進行篩選與組裝，迴圈內 0 次 SQL 查詢！
        # 依商品最新下單時間排序，最近買的商品對應的活動排最前面
        for cp in sorted(campaign_products, key=lambda cp: product_rank[cp.product_id]):
            campaign = cp.campaign

            if not campaign:
                continue

            campaign_id = campaign.campaign_id
            campaign_id_str = str(campaign_id)

            # 排除已申請過與重複出現的活動
            if campaign_id in applied_campaign_ids or campaign_id_str in seen_campaign_ids:
                continue

            seen_campaign_ids.add(campaign_id_str)

            approved_count = Application.objects.filter(
                campaign=campaign, status="approved"
            ).count()
            is_full = (
                campaign.recruit_limit is not None
                and approved_count >= campaign.recruit_limit
            )

            campaigns_data.append({
                "order_id": product_order_map.get(cp.product_id, ""),
                "campaign_id": campaign_id_str,
                "campaign_name": campaign.name,
                "campaign_image": cp.product.image_url if cp.product else None,
                "apply_status": 0,
                "recruit_limit": campaign.recruit_limit,
                "approved_count": approved_count,
                "is_full": is_full,
                # 分潤條件：KOC 申請前就看得到這個活動是固定還是階層式、各層幾 %
                "commission": campaign_commission_summary(campaign),
            })

        return Response({
            "success": True,
            "err": "",
            "campaigns": campaigns_data
        })

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("活動列表讀取失敗"),
            "campaigns": []
        }, status=500)


# 顯示已申請代言
def _auto_approve_overdue_for_user(user_id):
    """KOC 看自己的申請時，順便把超過 72 小時廠商沒處理的申請自動通過（見 vendor.auto_approve_overdue_applications）。"""
    if not user_id:
        return
    from api.views.vendor import auto_approve_overdue_applications
    koc = KOC.objects.filter(user_id=user_id).only('koc_id').first()
    if koc:
        auto_approve_overdue_applications(koc_id=koc.koc_id)


@api_view(['GET'])
@permission_classes([AllowAny])
def get_applied_campaign_list(request):
    user_id = request.query_params.get('user_id')
    _auto_approve_overdue_for_user(user_id)

    if not user_id:
        return Response({
            "success": False,
            "err": "缺少必要參數: user_id",
            "campaigns": []
        }, status=400)

    try:
        # 🔥 優化 1：直接透過 koc__user__user_id 跨表查詢！
        # 省去先查 KOC 再查 Application 的來回 1 次 SQL 時間
        # 最新下單的商品排最前面
        applications = Application.objects.filter(
            koc__user__user_id=user_id
        ).select_related('campaign').order_by('-order__created_at', '-application_id')

        if not applications.exists():
            return Response({
                "success": True,
                "err": "",
                "campaigns": []
            })

        # 🔥 優化 2：先把所有的 campaign_id 收集起來
        campaign_ids = [app.campaign_id for app in applications]

        # 🔥 優化 3：在迴圈外部「一次性」向印度 DB 查出所有相關圖片（只對 DB 發送 1 次 SQL）
        campaign_products = CampaignProduct.objects.filter(
            campaign_id__in=campaign_ids
        ).select_related('product')

        # 轉成 Python 字典 Mapping，方便 $O(1)$ 快速對照
        image_map = {}
        for cp in campaign_products:
            if cp.campaign_id not in image_map and cp.product:
                image_map[cp.campaign_id] = cp.product.image_url

        # 🔥 優化 4：在記憶體中組裝資料，迴圈內完全不觸發任何 SQL！
        campaigns_data = []
        for app in applications:
            campaigns_data.append({
                "application_id": str(app.application_id),
                "campaign_id": str(app.campaign_id),
                "campaign_name": app.campaign.name,
                "campaign_image": image_map.get(app.campaign_id, None),
            })

        return Response({
            "success": True,
            "err": "",
            "campaigns": campaigns_data
        })

    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("已申請活動讀取失敗"),
            "campaigns": []
        }, status=500)

# 代言申請 
def _client_ip(request):
    # Render 等反向代理會把真實來源放在 X-Forwarded-For 的第一個
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip() or None
    return request.META.get('REMOTE_ADDR') or None


def _is_true(value):
    return value is True or str(value).strip().lower() in ('true', '1')


# 申請任務前要勾選同意的條款（內容與版本在 constants.MISSION_APPLY_TERMS）
@api_view(['GET'])
@permission_classes([AllowAny])
def mission_apply_terms(request):
    return Response({
        'success': True,
        'err': '',
        'terms_version': MISSION_APPLY_TERMS_VERSION,
        'title': MISSION_APPLY_TERMS_TITLE,
        'summary': MISSION_APPLY_TERMS_SUMMARY,
        'acks': MISSION_APPLY_TERMS_ACKS,
        'preamble': MISSION_APPLY_TERMS_PREAMBLE,
        'sections': MISSION_APPLY_TERMS,
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def apply_mission(request):
    sync_expired_koc_suspensions()

    koc_id = request.data.get('koc_id')
    order_id = request.data.get('order_id')
    campaign_id = request.data.get('campaign_id')

    if not all([koc_id, order_id, campaign_id]):
        return Response({
            "success": False,
            "err": "缺少必要參數: koc_id, order_id 或 campaign_id",
            "application_id": "",
            "status": "pending"
        }, status=400)

    try:
        koc_profile = KOC.objects.filter(koc_id=koc_id).first()
        if not koc_profile:
            return Response({
                "success": False,
                "err": "找不到該 KOC 帳號，請確認是否已轉換身份",
                "application_id": "",
                "status": "pending"
            }, status=400)

        if koc_profile.is_suspended:
            until_text = koc_profile.suspended_until.strftime('%Y-%m-%d') if koc_profile.suspended_until else ''
            return Response({
                "success": False,
                "err": f"您的接案權限已被凍結{f'至 {until_text}' if until_text else ''}，暫時無法申請新案件",
                "application_id": "",
                "status": "pending"
            }, status=403)

        # 前端雖然會在審核通過前擋住「申請接案」的入口，但這支 API 本身也要擋，
        # 不能只靠前端 UI 隔絕——不然知道自己 koc_id 的人可以直接打 API 跳過審核。
        if koc_profile.approval_status != 'approved':
            return Response({
                "success": False,
                "err": "您的 KOC 身份審核尚未通過，無法申請接案",
                "application_id": "",
                "status": "pending"
            }, status=403)

        # 訂單必須是這個 KOC 本人買的、且已完成（跟 get_available_campaign_list 清單用的條件一致）——
        # 不然隨便填一個別人的 order_id，或下單後馬上取消，一樣能申請，「先買才能接案」就形同虛設。
        order_items = OrderItem.objects.filter(
            order_id=order_id,
            order__user_id=koc_profile.user_id,
            order__order_status='completed',
        ).select_related('product')
        if not order_items.exists():
            return Response({
                "success": False,
                "err": "找不到您本人已完成的該筆訂單，無法申請",
                "application_id": "",
                "status": "pending"
            }, status=400)
            
        purchased_products = [item.product for item in order_items]
        
        is_valid_campaign = CampaignProduct.objects.filter(
            campaign_id=campaign_id,
            product__in=purchased_products
        ).exists()
        
        if not is_valid_campaign:
            return Response({
                "success": False,
                "err": "該訂單商品並未參與此代言活動，無法申請",
                "application_id": "",
                "status": "pending"
            }, status=400)
            
        # 確保 filter 後面都加上 _id 精準比對外鍵值
        existing_app = Application.objects.filter(
            koc_id=koc_id,
            order_id=order_id,
            campaign_id=campaign_id
        ).first()
        
        if existing_app:
            return Response({
                "success": True,
                "err": "此訂單已申請過該活動",
                "application_id": str(existing_app.application_id),
                "status": str(existing_app.status)  
            })

        # 招募人數已達上限，直接擋掉新申請（前端「已額滿」提示只是體驗層，
        # 這裡才是真正的防線，避免使用者繞過前端直接打 API）
        campaign_obj = Campaigns.objects.filter(campaign_id=campaign_id).first()
        # 平台還沒設定優惠碼折扣的活動不能申請（清單看不到，這裡擋直接打 API）
        if campaign_obj and campaign_obj.status == 'pending_discount':
            return Response({
                "success": False,
                "err": "此活動尚未開放申請",
                "application_id": "",
                "status": "pending"
            }, status=400)
        if campaign_obj and campaign_obj.recruit_limit is not None:
            approved_count = Application.objects.filter(
                campaign_id=campaign_id, status="approved"
            ).count()
            if approved_count >= campaign_obj.recruit_limit:
                return Response({
                    "success": False,
                    "err": "此活動招募人數已額滿，無法再申請",
                    "application_id": "",
                    "status": "pending"
                }, status=400)

        # 每次申請都要勾選同意《分享夥伴推廣任務申請暨內容責任確認條款》目前版本。
        # 前端拿的是舊版（條款剛改版）回 409，前端會重新讀條款請 KOC 再確認一次。
        terms_version = request.data.get('terms_version')
        if not terms_version or not _is_true(request.data.get('terms_agreed')):
            return Response({
                "success": False,
                "err": "請先閱讀並同意分享任務申請條款",
                "need_terms": True,
                "application_id": "",
                "status": "pending"
            }, status=400)
        if terms_version != MISSION_APPLY_TERMS_VERSION:
            return Response({
                "success": False,
                "err": "分享任務申請條款已更新，請重新閱讀後再申請",
                "need_terms": True,
                "terms_version": MISSION_APPLY_TERMS_VERSION,
                "application_id": "",
                "status": "pending"
            }, status=409)

        # 申請與條款同意紀錄要一起成功或一起失敗
        with transaction.atomic():
            # 確保 create 後面也加上 _id
            new_application = Application.objects.create(
                koc_id=koc_id,
                order_id=order_id,
                campaign_id=campaign_id,
                status="pending"
            )
            MissionApplyTermsConsent.objects.create(
                user_id=koc_profile.user_id,
                application=new_application,
                campaign_id_snapshot=str(campaign_id),
                order_id_snapshot=str(order_id),
                terms_version=MISSION_APPLY_TERMS_VERSION,
                content_hash=MISSION_APPLY_TERMS_HASH,
                ip_address=_client_ip(request),
                user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500],
            )

        # 活動交給平台審核：一申請就自動通過（名額滿了或建立任務失敗就維持待審，留給平台處理）
        auto_approved = False
        if campaign_obj and campaign_obj.review_mode == 'platform':
            from api.views.vendor import auto_approve_application
            auto_approved = auto_approve_application(new_application)

        # 通知廠商有新的 KOC 申請（或已自動加入）；通知寫入失敗不影響申請本身成功與否。
        if campaign_obj and campaign_obj.vendor_id:
            from api.notifications import create_notification
            koc_name = koc_profile.user.display_name or koc_profile.user.name if koc_profile.user else ''
            create_notification(
                vendor=campaign_obj.vendor,
                category='koc',
                title='有新的 KOC 加入案件' if auto_approved else '有新的 KOC 申請案件',
                body=(
                    f'{koc_name} 加入了案件「{campaign_obj.name}」（此活動由平台處理，已自動加入）。'
                    if auto_approved else
                    f'{koc_name} 申請了案件「{campaign_obj.name}」，請盡快確認。'
                ),
                reference_type='vendor_review',
                reference_id=str(new_application.application_id),
            )

        return Response({
            "success": True,
            "err": "",
            "application_id": str(new_application.application_id),
            "status": new_application.status
        })
        
    except Exception:
        return Response({
            "success": False,
            "err": internal_error_message("任務申請失敗"),
            "application_id": "",
            "status": "pending"
        }, status=500)
    


# TODO: 目前系統尚未接上登入驗證機制，以下 GET API 暫時不檢查請求者身份是否與資料歸屬一致。
# 等登入/Token 機制完成後，需要補上「只能查自己任務」的權限檢查。
#顯示審核狀態
@api_view(['GET'])
@permission_classes([AllowAny])
def get_application_list(request):
    user_id = request.query_params.get('User_id')
    _auto_approve_overdue_for_user(user_id)
    status_param = request.query_params.get('status', '0')

    if not user_id:
        return Response({
            "success": False,
            "err": "User_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        db_status = APPLICATION_STATUS_REVERSE_MAP[int(status_param)]
    except (ValueError, KeyError):
        return Response({
            "success": False,
            "err": "status 參數不正確"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # applications = Application.objects.filter(koc=koc, status=db_status).select_related('campaign')
    # 最新下單的商品排最前面
    applications = list(Application.objects.filter(
        koc=koc, status=db_status
    ).select_related('campaign__vendor').order_by('-order__created_at', '-application_id'))  # 加上 __vendor

    # 🔥 批次查出所有活動的商品圖片，避免迴圈內逐一查詢
    campaign_ids = [app.campaign_id for app in applications]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    image_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in image_map and cp.product:
            image_map[cp.campaign_id] = cp.product.image_url

    # 🔥 批次查出所有申請對應的優惠碼，避免迴圈內逐一查詢
    coupons = CouponNew.objects.filter(
        kocmission__application__in=applications
    ).select_related('kocmission').order_by('-coupon_id')
    coupon_map = {}
    for coupon in coupons:
        application_id = coupon.kocmission.application_id
        if application_id not in coupon_map:
            coupon_map[application_id] = coupon

    result = []
    for app in applications:
        campaign_image = image_map.get(app.campaign_id)

        coupon = coupon_map.get(app.application_id)
        coupon_status = COUPON_STATUS_CODE_MAP[coupon.status] if coupon else None

        result.append({
            "application_id": str(app.application_id),
            "campaign_name": app.campaign.name,
            "campaign_image": campaign_image,
            "status": APPLICATION_STATUS_CODE_MAP[app.status],
            "promotion_code": coupon.promotion_code if coupon else None,
            "coupon_status": coupon_status,
            "vendor_name": app.campaign.vendor.company_name,  # 新增廠商名稱
            "deadline": app.campaign.end_date.strftime('%Y-%m-%d') if app.campaign.end_date else None,  # 新增截止時間
            "reject_reason": app.reject_reason if app.status == 'rejected' else None,
        })

    return Response({
        "success": True,
        "err": "",
        "application": result
    }, status=http_status.HTTP_200_OK)


# 刪除未通過申請紀錄
@api_view(['DELETE'])
@permission_classes([AllowAny])
def remove_application(request, application_id):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        application = Application.objects.get(application_id=application_id, koc=koc)
    except Application.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的申請紀錄"
        }, status=http_status.HTTP_404_NOT_FOUND)

    if application.status != 'rejected':
        return Response({
            "success": False,
            "err": "只能移除已退件的申請紀錄"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    application.delete()

    return Response({
        "success": True,
        "err": ""
    }, status=http_status.HTTP_200_OK)
