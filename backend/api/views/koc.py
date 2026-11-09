import logging
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from api.account_security import email_changed, email_in_use, require_password, start_email_change
from api.coupon_usage import UNPAID_PAYMENT_STATUSES
from api.bank_accounts import (
    bank_info_changed, mask_bank_account, notify_bank_change,
    validate_bank_account_input, validate_bank_code_input,
)
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import HttpResponseRedirect
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate, TruncWeek, TruncMonth
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny   # 引入「允許任何人」
from rest_framework import status as http_status
from ..serializers import (
    MissionSubmitSerializer,
    UpdateKOCProfileSerializer,
    MissionDetailSerializer,
    ApplicationListItemSerializer,
    MissionListItemSerializer,
    MissionStageCountsSerializer,
    RevenueHistoryItemSerializer,
    AnalyticsListItemSerializer,
    AnalyticsDetailSerializer,
    SaveDraftSerializer,  
    KOCApplySerializer,
)
from api.promo_codes import clean_handle
from api.koc_commission import campaign_commission_summary, earnings_rate_breakdown, format_commission_rate, get_mission_tier_progress
from api.error_messages import internal_error_message, serializer_error_message
from api.models import User, Order, OrderItem, Campaigns, CampaignProduct, Product, Application, KOC, KOCMissionNew, Submissions, CouponNew, KocLinkClickDaily, KocWallet, Earnings, ChatRoom, Message, Payouts, RemunerationForm, RemunerationFormFile, MissionApplyTermsConsent
from .constants import (
    APPLICATION_STATUS_REVERSE_MAP,
    APPLICATION_STATUS_CODE_MAP,
    STAGE_CODE_MAP,
    COUPON_STATUS_CODE_MAP,
    SUBMISSION_TYPE_MAP,
    SUBMISSION_STATUS_CODE_MAP,
    STAGE_ALLOWED_SUBMISSION_TYPE,
    STAGES_ALLOWING_TEXT_DRAFT,
    EARNINGS_STATUS_CHOICES_MAP,
    EARNINGS_STATUS_CODE_MAP,
    REMUNERATION_SERVICE_CONTENT,
    MAX_VIOLATION_COUNT,
    is_probably_bot_click,
    sync_expired_promoting_missions,
    sync_expired_koc_suspensions,
    record_koc_violation,
    exclude_hidden_missions,
    is_mission_hidden,
    MISSION_APPLY_TERMS,
    MISSION_APPLY_TERMS_ACKS,
    MISSION_APPLY_TERMS_HASH,
    MISSION_APPLY_TERMS_PREAMBLE,
    MISSION_APPLY_TERMS_SUMMARY,
    MISSION_APPLY_TERMS_TITLE,
    MISSION_APPLY_TERMS_VERSION,
)
from api.auth_tokens import current_user_id
from api.tax_form_files import (
    TaxFormFileError,
    file_response,
    read_tax_form_upload,
    serialize_tax_form_file,
    store_tax_form_file,
)

logger = logging.getLogger(__name__)


def _own_mission_q(request, prefix=''):
    """
    登入的 KOC（AuthTokenMiddleware 設的 current_user_id(request)）自己的任務。
    任務的 koc 欄位可能是空的（舊資料），這時看報名紀錄上的 KOC。
    只帶 KOCMission_id／room_id 的 API 一律加上這個條件，避免拿別人的任務編號看或改別人的任務。
    """
    user_id = current_user_id(request)
    return (
        Q(**{f'{prefix}koc__user_id': user_id})
        | Q(**{f'{prefix}koc__isnull': True, f'{prefix}application__koc__user_id': user_id})
    )


# 獲取koc個人資料
@api_view(['GET'])
@permission_classes([AllowAny])
def get_koc_profile(request):
    user_id = request.query_params.get('user_id')

    if not user_id:
        return Response({
            "success": False,
            "err": "user_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        user = User.objects.select_related('koc_profile').get(pk=user_id)
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        koc = user.koc_profile
    except KOC.DoesNotExist:
        koc = None

    return Response({
        "success": True,
        "err": "",
        "display_name": user.display_name,
        "real_name": user.name,
        "phone": user.phone,
        "email": user.email,
        "password_updated_at": user.password_updated_at,
        "koc_id": koc.koc_id if koc else None,
        "approval_status": koc.approval_status if koc else None,
        "reject_reason": koc.reject_reason if koc else None,
        "address": koc.address if koc else None,
        "bank_account_masked": mask_bank_account(koc.bank_account) if koc else '',
        "bank_number": koc.bank_number if koc else None,
        "ig_account": koc.ig_account if koc else None,
        "fb_account": koc.fb_account if koc else None,
        "fb_url": koc.fb_url if koc else None,
        "threads_account": koc.threads_account if koc else None,
        "promo_handle": (koc.promo_handle or '') if koc else '',
    }, status=http_status.HTTP_200_OK)


# 設定推廣代號（組進之後核准任務的專屬優惠碼，例如 SB-TEA-AMY-3X）。
# 已經發出去的優惠碼不會跟著改，避免 KOC 貼文裡的碼失效。空字串代表取消代號。
@api_view(['POST'])
@permission_classes([AllowAny])
def update_koc_promo_handle(request):
    handle, error = clean_handle(request.data.get('promo_handle'))
    if error:
        return Response({"success": False, "err": error}, status=http_status.HTTP_400_BAD_REQUEST)

    koc = KOC.objects.filter(user_id=request.data.get('user_id')).first()
    if koc is None:
        return Response({"success": False, "err": "此使用者尚未成為 KOC"}, status=http_status.HTTP_404_NOT_FOUND)

    if handle and KOC.objects.filter(promo_handle=handle).exclude(pk=koc.pk).exists():
        return Response({"success": False, "err": "這個代號已經有人使用，請換一個"}, status=http_status.HTTP_400_BAD_REQUEST)

    koc.promo_handle = handle or None
    try:
        koc.save(update_fields=['promo_handle'])
    except IntegrityError:
        # 兩個人同時搶同一個代號
        return Response({"success": False, "err": "這個代號已經有人使用，請換一個"}, status=http_status.HTTP_400_BAD_REQUEST)
    return Response({"success": True, "promo_handle": koc.promo_handle or ''})


# 修改KOC資料 
@api_view(['POST'])
@permission_classes([AllowAny])
def update_koc_profile(request):
    serializer = UpdateKOCProfileSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        user = User.objects.select_related('koc_profile').get(pk=data['user_id'])
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    try:
        koc = user.koc_profile
    except KOC.DoesNotExist:
        return Response({
            "success": False,
            "err": "此使用者尚未成為 KOC"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 要先檢查，密碼錯就整筆都不存
    previous_email = user.email
    bank_changed = bank_info_changed({"bank_account": koc.bank_account, "bank_number": koc.bank_number}, data)
    email_was_changed = email_changed(previous_email, data.get('email'))
    if bank_changed or email_was_changed:
        action = '變更 Email' if email_was_changed and not bank_changed else '變更銀行帳戶'
        denied = require_password(f"koc:{koc.koc_id}", user.password, data.get('current_password'), action)
        if denied:
            return denied

    # 更新 User 表欄位
    if data.get('user_name'):
        user.name = data['user_name']
    if data.get('display_name') is not None:
        user.display_name = data['display_name']
    if data.get('phone'):
        user.phone = data['phone']
    # Email 不在這裡直接變更：驗證碼寄到新信箱，輸入後才生效（見 api/account_security.py）
    email_pending = None
    if email_was_changed:
        if email_in_use(user, data['email']):
            return Response({
                "success": False,
                "err": "此 email 已被使用"
            }, status=http_status.HTTP_400_BAD_REQUEST)
        try:
            email_pending = start_email_change(user, user.display_name or user.name, data['email'])
        except Exception:
            logger.exception('變更 Email 驗證碼寄送失敗（user_id=%s）', user.user_id)
            return Response({
                "success": False,
                "err": "驗證碼寄送失敗，請稍後再試；這次的修改都沒有儲存"
            }, status=http_status.HTTP_502_BAD_GATEWAY)
    user.save()

    # 更新 KOC 表欄位
    if data.get('bank_account') is not None:
        koc.bank_account = data['bank_account']
    if data.get('bank_number') is not None:
        koc.bank_number = data['bank_number']
    if data.get('address') is not None:
        koc.address = data['address']
    if data.get('fb_account') is not None:      # 新增
        koc.fb_account = data['fb_account']
    if data.get('fb_url') is not None:
        koc.fb_url = data['fb_url']
    if data.get('ig_account') is not None:      # 新增
        koc.ig_account = data['ig_account']
    if data.get('threads_account') is not None:  # 新增
        koc.threads_account = data['threads_account']
    koc.save()

    if bank_changed:
        notify_bank_change(
            user.display_name or user.name, [previous_email, user.email], koc.bank_number, koc.bank_account,
        )
    return Response({
        "success": True,
        "err": "",
        "user_id": user.user_id,
        "email_pending": email_pending,
    }, status=http_status.HTTP_200_OK)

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

        order_items = OrderItem.objects.filter(order_id=order_id).select_related('product')
        if not order_items.exists():
            return Response({
                "success": False,
                "err": "找不到該筆訂單明細",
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
    
#繳交、修改文案/作品
@api_view(['POST'])
@permission_classes([AllowAny])
def mission_submit(request):
    serializer = MissionSubmitSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).get(pk=data['KOCMission_id'])
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    submission_type_db = SUBMISSION_TYPE_MAP[data['submission_type']]
    if submission_type_db == 'text':
        return Response({
            "success": False,
            "err": "已不需要提交文案給廠商確認，請直接發佈貼文並上傳作品連結"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 驗證目前 stage 是否允許這種提交類型
    allowed_type = STAGE_ALLOWED_SUBMISSION_TYPE.get(mission.stage)
    if allowed_type is None:
        return Response({
            "success": False,
            "err": "目前任務階段不允許提交"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    if submission_type_db != allowed_type:
        return Response({
            "success": False,
            "err": "提交類型與目前任務階段不符"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 防止重複提交：審核中或已通過時不可再次提交
    existing = Submissions.objects.filter(
        kocmission=mission,
        submission_type=submission_type_db,
        status__in=['pending', 'approved']
    ).exists()
    if existing:
        return Response({
            "success": False,
            "err": "請勿重複提交"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    # 正式提交前，刪除同類型的草稿(這段是新增的)
    Submissions.objects.filter(
        kocmission=mission,
        submission_type=submission_type_db,
        status='draft'
    ).delete()

    submission = Submissions.objects.create(
        kocmission=mission,
        submission_type=submission_type_db,
        text_content=data.get('text_content'),
        content_url=data.get('content_url'),
        status='pending',
        submitted_time=timezone.now(),
    )

    # 依提交類型，推進任務 stage（文案已不再提交，只剩作品連結）
    if submission_type_db == 'link':
        # 連結提交後，優惠碼立刻啟用(解法一：不等廠商審核)
        try:
            coupon = CouponNew.objects.get(kocmission=mission)
            if coupon.status == 'inactive':
                coupon.status = 'active'
                coupon.save()
        except CouponNew.DoesNotExist:
            # 這個任務沒有對應的優惠碼，跳過(不報錯，繼續正常回傳)
            pass
        # 連結提交後進入推廣中，等活動截止日到期才會自動轉為已結案
        mission.stage = 'promoting'
        mission.save()

    return Response({
        "success": True,
        "err": "",
        "submission_id": str(submission.submission_id),
        "status": SUBMISSION_STATUS_CODE_MAP[submission.status]
    }, status=http_status.HTTP_200_OK)

# 儲存草稿
@api_view(['POST'])
@permission_classes([AllowAny])
def save_draft(request):
    serializer = SaveDraftSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).get(pk=data['KOCMission_id'])
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的 KOC 任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    submission_type_db = SUBMISSION_TYPE_MAP[data['submission_type']]

    # 文案草稿是 KOC 自己的撰寫區（可搭配 AI 檢測），不會送給廠商，待發佈／推廣中都能存；
    # 連結草稿仍照 mission_submit 的階段規則
    if submission_type_db == 'text':
        allowed_type = 'text' if mission.stage in STAGES_ALLOWING_TEXT_DRAFT else None
    else:
        allowed_type = STAGE_ALLOWED_SUBMISSION_TYPE.get(mission.stage)
    if allowed_type is None:
        return Response({
            "success": False,
            "err": "目前任務階段不允許儲存草稿"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    if submission_type_db != allowed_type:
        return Response({
            "success": False,
            "err": "提交類型與目前任務階段不符"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    # 如果已經有草稿，直接更新；沒有就新建一筆
    # 注意：這裡只針對 draft 狀態，不會動到 pending/approved 的資料
    draft = Submissions.objects.filter(
        kocmission=mission,
        submission_type=submission_type_db,
        status='draft'
    ).first()

    if draft:
        # 更新既有草稿
        draft.text_content = data.get('text_content')
        draft.content_url = data.get('content_url')
        draft.save()
    else:
        # 新建草稿
        draft = Submissions.objects.create(
            kocmission=mission,
            submission_type=submission_type_db,
            text_content=data.get('text_content'),
            content_url=data.get('content_url'),
            status='draft',
        )

    return Response({
        "success": True,
        "err": "",
    }, status=http_status.HTTP_200_OK)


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

#獲取任務不同階段內容
@api_view(['GET'])
@permission_classes([AllowAny])
def mission_get_detail(request):
    sync_expired_promoting_missions()

    mission_id = request.query_params.get('KOCMission_id')

    if not mission_id:
        return Response({
            "success": False,
            "err": "KOCMission_id 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).select_related('application__campaign').get(pk=mission_id)
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 已結束超過 30 天的任務不再顯示詳情（軟隱藏，資料庫仍保留）
    if is_mission_hidden(mission):
        return Response({
            "success": False,
            "err": "此任務已超過顯示期限"
        }, status=http_status.HTTP_404_NOT_FOUND)

    #latest_submission = Submissions.objects.filter(kocmission=mission).order_by('-submitted_time').first()
    latest_submission = Submissions.objects.filter(
        kocmission=mission,
        status__in=['pending', 'revising', 'approved']
    ).order_by('-submission_id').first()

    # 另外查草稿(只查 text 類型的草稿，因為文字框只對應文案草稿)
    draft = Submissions.objects.filter(
        kocmission=mission,
        submission_type='text',
        status='draft'
    ).first()

    # 查詢這個任務對應的優惠碼
    coupon = CouponNew.objects.filter(kocmission=mission).first()

    earnings_total = 0
    if mission.stage in ('promoting', 'completed'):
        earnings_total = Earnings.objects.filter(
            kocmission=mission,
            status__in=['pending', 'withdrawable', 'transferred']
        ).aggregate(total=Sum('amount'))['total'] or 0

    return Response({
        "success": True,
        "err": "",
        "KOCMission_id": str(mission.kocmission_id),
        "campaign_name": mission.application.campaign.name,
        "campaign_description": mission.application.campaign.description,
        # 推廣文案：廠商勾選「直接使用商品簡介」時，改給活動商品的簡介文字與說明圖／PDF
        **_mission_promo_copy(mission.application.campaign),
        "stage": STAGE_CODE_MAP[mission.stage],
        "end_reason": mission.end_reason,
        "text_content": latest_submission.text_content if latest_submission else None,
        "file_url": latest_submission.content_url if latest_submission else None,
        "vendor_feedback": latest_submission.vendor_feedback if latest_submission else None,
        "draft_content": draft.text_content if draft else None,  # 新增這個
        "promotion_code": coupon.promotion_code if coupon else None,
        "coupon_status": coupon.status if coupon else None,
        # 這組優惠碼的折扣（平台設定），任務頁顯示給 KOC 推廣時參考
        **_mission_coupon_discount(mission),
        "earnings_total": earnings_total,
    }, status=http_status.HTTP_200_OK)

def _mission_coupon_discount(mission):
    rule = CampaignProduct.objects.filter(campaign_id=mission.application.campaign_id).order_by("pk").first()
    return {
        "discount_type": rule.discount_type if rule else None,
        "discount_value": float(rule.discount_value) if rule else None,
    }


def _mission_promo_copy(campaign):
    """
    KOC 任務頁的推廣文案（文字與廠商另外附的素材圖／PDF）。廠商沒另外寫、勾選「直接使用商品簡介」時，用活動商品當下的
    商品簡介（Product.description 與 description_files），商品簡介改了這裡會跟著變。
    回傳 promo_copy（文字）、promo_copy_files（附件）、promo_copy_source（campaign / product_description）。
    """
    if not campaign.promo_copy_from_description:
        return {
            "promo_copy": campaign.promo_copy,
            "promo_copy_files": campaign.promo_copy_files or [],
            "promo_copy_source": "campaign",
        }

    products = [
        cp.product
        for cp in CampaignProduct.objects.filter(campaign=campaign).select_related("product").order_by("pk")
    ]
    texts = [(product.description or "").strip() for product in products]
    return {
        "promo_copy": "\n\n".join(text for text in texts if text),
        "promo_copy_files": [file for product in products for file in (product.description_files or [])],
        "promo_copy_source": "product_description",
    }


#獲取任務完整狀態
@api_view(['GET'])
@permission_classes([AllowAny])
def get_mission_list(request):
    sync_expired_promoting_missions()

    user_id = request.query_params.get('User_id')
    stage_param = request.query_params.get('stage')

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

    missions = exclude_hidden_missions(
        KOCMissionNew.objects.filter(koc=koc).select_related('application__campaign__vendor')
    )

    # stage 是可選參數：如果有帶，篩出特定階段；沒帶就回全部階段（給前端自己分組用）
    if stage_param is not None:
        stage_reverse_map = {v: k for k, v in STAGE_CODE_MAP.items()}
        try:
            db_stage = stage_reverse_map[int(stage_param)]
        except (ValueError, KeyError):
            return Response({
                "success": False,
                "err": "stage 參數不正確"
            }, status=http_status.HTTP_400_BAD_REQUEST)
        missions = missions.filter(stage=db_stage)

    missions = list(missions)

    # 🔥 批次查出所有任務對應活動的商品圖片，避免迴圈內逐一查詢
    campaign_ids = [mission.application.campaign_id for mission in missions]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    image_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in image_map and cp.product:
            image_map[cp.campaign_id] = cp.product.image_url

    # 🔥 批次查出所有推廣中／已結案任務的分潤總額，避免迴圈內逐一查詢
    earning_visible_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage in ('promoting', 'completed')
    ]
    earnings_totals = (
        Earnings.objects.filter(
            kocmission_id__in=earning_visible_mission_ids,
            status__in=['pending','withdrawable', 'transferred']
        )
        .values('kocmission_id')
        .annotate(total=Sum('amount'))
    )
    earnings_map = {row['kocmission_id']: row['total'] for row in earnings_totals}

    # 🔥 批次查出「文案被退回、還沒重新提交」的任務，讓撰寫文案分頁能顯示「文案退回，請修改」
    # 而不是跟全新任務一樣顯示「撰寫中」。同一個任務可能被退回過好幾次，只留最新一筆的意見。
    writing_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage == 'writing'
    ]
    revising_feedback_map = {}
    revising_submissions = Submissions.objects.filter(
        kocmission_id__in=writing_mission_ids,
        submission_type='text',
        status='revising'
    ).order_by('kocmission_id', '-submission_id')
    for submission in revising_submissions:
        if submission.kocmission_id not in revising_feedback_map:
            revising_feedback_map[submission.kocmission_id] = submission.vendor_feedback

    today = timezone.localdate()

    result = []
    for mission in missions:
        campaign = mission.application.campaign
        campaign_image = image_map.get(campaign.campaign_id)
        vendor_feedback = revising_feedback_map.get(mission.kocmission_id)

        # 任務是否已過期：不管卡在哪個階段，只要現在日期超過「活動截止日 + 推廣寬限天數」
        # 就算過期。已結案(completed)代表任務本身有正常跑完，不算過期；
        # promoting 階段另外有 sync_expired_promoting_missions 用 end_date（不含寬限期）
        # 提早轉成 completed，所以實務上這裡主要會抓到卡在撰寫/審核/上傳階段沒完成的任務。
        is_expired = (
            mission.stage != 'completed'
            and campaign.end_date is not None
            and today > (campaign.end_date + timedelta(days=campaign.promo_days or 0)).date()
        )

        result.append({
            "KOCMission_id": str(mission.kocmission_id),
            "campaign_name": campaign.name,
            "campaign_image": campaign_image,
            "stage": STAGE_CODE_MAP[mission.stage],
            "vendor_name": campaign.vendor.company_name,
            "deadline": campaign.end_date.strftime('%Y-%m-%d') if campaign.end_date else None,
            "earnings_total": earnings_map.get(mission.kocmission_id, 0) if mission.stage in ('promoting', 'completed') else 0,
            "is_revising": vendor_feedback is not None,
            "vendor_feedback": vendor_feedback,
            "is_expired": is_expired,
            "end_reason": mission.end_reason,
        })

    return Response({
        "success": True,
        "err": "",
        "missions": result
    }, status=http_status.HTTP_200_OK)


def _get_undeclared_amount(koc):
    """
    這個 KOC 目前有多少分潤還沒被納入任何一張勞務報酬單。
    只算 withdrawable（已經計入 KocWallet.balance_available）的分潤——pending 是改制前
    的舊資料殘留，現在的分潤建立時一律直接是 withdrawable，不會再有新的 pending。
    不過濾的話，舊的 pending 分潤會被算進申報金額，但它根本沒進可提領餘額，審核通過後
    用 balance_available 反推確定撥款金額時就會對不起來（申報的比實際能撥款的多）。
    """
    return Earnings.objects.filter(
        user=koc.user, remuneration_form__isnull=True, status='withdrawable'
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
    不帶 form_id：預覽「現在馬上申報／重新提交的話」會是多少錢——目前所有還沒申報過的
    分潤加總，若剛好有一張被退回、待重新提交的單，會一併加上那張單的金額（跟
    submit_tax_form_file 重新提交時的合併邏輯一致），給 KOC 在正式送出檔案前
    先把單子印出來看金額用。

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
    把「目前所有還沒申報過的分潤」加總成一筆金額，開一張新的單。
    URL: /koc/mission/submitTaxFormFile

    檔案存在 R2 私有空間，每次提交都新增一筆 RemunerationFormFile（舊的保留）。
    同時間只能有一張進行中的單：如果上一張還在審核中，不能再開新的；如果上一張被
    退回，只能在同一張單上重新提交（換檔案、重新送審）——這時候會順便把退回期間
    新累積的未申報分潤一起併進這張單，金額可能因此變大。回傳的 amount_changed
    會標示金額是否因此變動，前端要提醒 KOC 金額變了的話記得重新列印、簽名。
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
    if not open_form and not Earnings.objects.filter(
        user=koc.user, remuneration_form__isnull=True, status='withdrawable'
    ).exists():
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

            newly_undeclared = Earnings.objects.select_for_update().filter(
                user=koc.user, remuneration_form__isnull=True, status='withdrawable'
            )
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
            undeclared_earnings = Earnings.objects.select_for_update().filter(
                user=koc.user, remuneration_form__isnull=True, status='withdrawable'
            )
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


#計算任務次數
@api_view(['GET'])
@permission_classes([AllowAny])
def get_mission_stage_counts(request):
    sync_expired_promoting_missions()

    user_id = request.query_params.get('User_id')
    # 跟 get_application_list 用同一套前置處理，不然徽章數字會把「已經超時自動
    # 核准、只是還沒被任何列表 API 觸發轉換」的申請也算進去，跟列表對不起來
    _auto_approve_overdue_for_user(user_id)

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

    # 1. 查 Application，依 status 分組計算數量
    application_counts_qs = (
        Application.objects
        .filter(koc=koc)
        .values('status')
        .annotate(count=Count('application_id'))
    )
    application_result = {status_key: 0 for status_key in APPLICATION_STATUS_CODE_MAP.keys()}
    for row in application_counts_qs:
        application_result[row['status']] = row['count']

    # 2. 查 KOCMissionNew，依 stage 分組計算數量（已結束超過顯示期限的要濾掉，
    # 不然徽章數字會跟列表頁實際看到的筆數對不起來）
    mission_counts_qs = (
        exclude_hidden_missions(KOCMissionNew.objects.filter(koc=koc))
        .values('stage')
        .annotate(count=Count('kocmission_id'))
    )
    mission_result = {stage_key: 0 for stage_key in STAGE_CODE_MAP.keys()}
    for row in mission_counts_qs:
        mission_result[row['stage']] = row['count']

    # 「資格審核」徽章 = 審核中 + 已退件但尚未被使用者移除的申請
    qualification_count = application_result['pending'] + application_result['rejected']

    # 「已結案」徽章 = 只算上次看過這個分頁之後才結案的任務（未讀數），不是歷史結案
    # 總數——不然看過一次之後紅點還是會一直留著。從沒看過（completed_tasks_seen_at
    # 是 null）就全部算未讀，跟 mission_result['completed'] 一致。
    if koc.completed_tasks_seen_at:
        completed_count = exclude_hidden_missions(
            KOCMissionNew.objects.filter(
                koc=koc,
                stage='completed',
                updated_at__gt=koc.completed_tasks_seen_at,
            )
        ).count()
    else:
        completed_count = mission_result['completed']

    return Response({
        "success": True,
        "err": "",
        "qualification": qualification_count,
        "writing": mission_result['writing'],
        "reviewing": mission_result['reviewing'],
        "publishing": mission_result['publishing'],
        "promoting": mission_result['promoting'],
        "completed": completed_count,
    }, status=http_status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
def mark_completed_tasks_seen(request):
    """
    KOC 打開首頁「已結案」分頁時呼叫，把 completed_tasks_seen_at 更新成現在時間，
    下次 get_mission_stage_counts 算的未讀數就不會再把這之前結案的任務算進去。
    URL: /koc/mission/markCompletedSeen
    data: { User_id }
    """
    user_id = request.data.get('User_id')
    if not user_id:
        return Response({'success': False, 'err': 'User_id 為必填'}, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        koc = KOC.objects.get(user_id=user_id)
    except KOC.DoesNotExist:
        return Response({'success': False, 'err': '找不到對應的 KOC'}, status=http_status.HTTP_404_NOT_FOUND)

    koc.completed_tasks_seen_at = timezone.now()
    koc.save(update_fields=['completed_tasks_seen_at'])

    return Response({
        'success': True,
        'err': '',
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
    # 這裡再依申報/審核狀態拆成三類給前端分開顯示，避免 KOC 以為錢隨時都能領：
    #   未申報金額：還沒掛到任何勞報單上
    #   已申報待確認：掛了勞報單，但那張單還沒審核通過
    #   確定撥款金額：掛的勞報單已審核通過，真正可以申請提領的部分
    try:
        wallet = koc.wallet  # KocWallet 的 related_name='wallet'
        total_balance = wallet.balance_available
    except KocWallet.DoesNotExist:
        total_balance = 0

    undeclared_amount = _get_undeclared_amount(koc)
    unapproved_amount = _get_unapproved_declared_amount(koc)
    confirmed_amount = max(0, total_balance - undeclared_amount - unapproved_amount)

    return Response({
        "success": True,
        "err": "",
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

# 獲取成效分析總表
@api_view(['GET'])
@permission_classes([AllowAny])
def get_analytics_list(request):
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

    # 只撈有優惠碼的任務(代表已經進到 publishing 以後的階段)
    missions = list(KOCMissionNew.objects.filter(
        koc=koc
    ).select_related('application__campaign'))

    # 🔥 批次查出所有任務的優惠碼，避免迴圈內逐一查詢
    coupons = CouponNew.objects.filter(kocmission__in=missions)
    coupon_map = {}
    for coupon in coupons:
        if coupon.kocmission_id not in coupon_map:
            coupon_map[coupon.kocmission_id] = coupon

    # 🔥 批次查出所有活動的商品圖片，避免迴圈內逐一查詢
    campaign_ids = [mission.application.campaign_id for mission in missions]
    campaign_products = CampaignProduct.objects.filter(
        campaign_id__in=campaign_ids
    ).select_related('product')
    image_map = {}
    for cp in campaign_products:
        if cp.campaign_id not in image_map and cp.product:
            image_map[cp.campaign_id] = cp.product.image_url

    # 🔥 批次查出已結案任務裡「還有分潤沒結算」的任務，避免迴圈內逐一查詢
    # 已結案且分潤已經結算完成（後台按過「結算分潤」，錢已經存進 koc_wallet）的任務，
    # 就不用再顯示在成效分析裡了
    completed_mission_ids = [
        mission.kocmission_id for mission in missions
        if mission.stage == 'completed'
    ]
    unsettled_mission_ids = set(
        Earnings.objects.filter(
            kocmission_id__in=completed_mission_ids,
            status='pending'
        ).values_list('kocmission_id', flat=True)
    )

    # 🔥 批次查出每個任務的累積分潤與「有效帶貨數量」，避免迴圈內逐一查詢。
    # 有效帶貨數量＝這個任務底下還沒被 cancelled 的分潤筆數（退貨全額退款會把
    # 對應的 Earnings 標成 cancelled，見 platform.py 的退貨處理），不是直接讀
    # coupon.usage_count——那個欄位是終身累計、退貨也不會扣回去，廠商後台的
    # 優惠碼統計還在用它，所以不能直接改那個欄位，只在這裡另外算一份給戰報用。
    commission_map = {}
    usage_count_map = {}
    for row in Earnings.objects.filter(
        kocmission_id__in=[m.kocmission_id for m in missions]
    ).exclude(status='cancelled').values('kocmission_id').annotate(
        total=Sum('amount'), count=Count('earnings_id')
    ):
        commission_map[row['kocmission_id']] = row['total']
        usage_count_map[row['kocmission_id']] = row['count']

    result = []
    for mission in missions:
        # 取得優惠碼(一個任務對應一個優惠碼)
        coupon = coupon_map.get(mission.kocmission_id)

        # 沒有優惠碼的任務不顯示在成效分析(還沒到 publishing 階段)
        if not coupon:
            continue

        # 已結案且分潤已結算完成的任務，不用再顯示在成效分析
        if mission.stage == 'completed' and mission.kocmission_id not in unsettled_mission_ids:
            continue

        # 取商品圖片
        campaign = mission.application.campaign
        campaign_image = image_map.get(campaign.campaign_id)

        # 戰報 EPC：這個任務累積分潤 / 短連結累積點擊數，見 koc_link_redirect
        click_count = coupon.click_count or 0
        commission = commission_map.get(mission.kocmission_id) or 0
        epc = round(commission / click_count, 2) if click_count else 0

        result.append({
            "KOCMission_id": str(mission.kocmission_id),
            "campaign_image": campaign_image,
            "campaign_name": campaign.name,
            "usage_count": usage_count_map.get(mission.kocmission_id, 0),
            "click_count": click_count,
            "epc": epc,
        })

    return Response({
        "success": True,
        "err": "",
        "analytics": result
    }, status=http_status.HTTP_200_OK)

# 獲取分析圖表
@api_view(['GET'])
@permission_classes([AllowAny])
def get_analytics_detail(request):
    mission_id = request.query_params.get('KOCMission_id')
    period = request.query_params.get('period')

    if not mission_id or not period:
        return Response({
            "success": False,
            "err": "KOCMission_id 與 period 為必填"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    if period not in ['week', 'month']:
        return Response({
            "success": False,
            "err": "period 只能是 week 或 month"
        }, status=http_status.HTTP_400_BAD_REQUEST)

    try:
        mission = KOCMissionNew.objects.filter(_own_mission_q(request)).select_related(
            'application__campaign'
        ).get(pk=mission_id)
    except KOCMissionNew.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的任務"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 取得這個任務的優惠碼
    coupon = CouponNew.objects.filter(kocmission=mission).first()
    if not coupon:
        return Response({
            "success": False,
            "err": "此任務尚未產生優惠碼"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 取得活動資訊
    campaign = mission.application.campaign
    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).select_related('product').first()
    campaign_image = campaign_product.product.image_url if campaign_product else None

    # 依 period 決定分組方式
    if period == 'week':
        trunc_fn = TruncDate('created_at')  # 依日期分組(週視圖每天一個點)
        label_format = '%m/%d'
    else:
        trunc_fn = TruncDate('created_at')  # 依日期分組(月視圖每天一個點)
        label_format = '%m/%d'

    # 查詢使用這個優惠碼的訂單，依日期分組統計筆數
    from django.utils import timezone
    now = timezone.now()

    if period == 'week':
        # 最近 7 天
        start_date = now - timezone.timedelta(days=6)
    else:
        # 最近 30 天
        start_date = now - timezone.timedelta(days=29)

    # 排除取消訂單跟還沒付款成功的訂單（含付款失敗、放棄結帳留下的 pending），
    # 不然每次重新結帳都會多算一筆，跟 has_used_coupon() 的排除條件一致。
    orders_by_date = (
        Order.objects
        .filter(
            promotion_code=coupon.promotion_code,
            created_at__gte=start_date
        )
        .exclude(order_status='cancelled')
        .exclude(payment_status__in=UNPAID_PAYMENT_STATUSES)
        .annotate(date=TruncDate('created_at'))
        .values('date')
        .annotate(count=Count('order_id'))
        .order_by('date')
    )

    # 把查詢結果轉成 dict 方便查找
    orders_dict = {
        row['date']: row['count']
        for row in orders_by_date
    }

    # 補齊每一天(沒有訂單的日期填 0)
    chart_data = []
    for i in range((now - start_date).days + 1):
        day = (start_date + timezone.timedelta(days=i)).date()
        chart_data.append({
            "x_label": day.strftime(label_format),
            "y_value": orders_dict.get(day, 0),
        })

    # 直接從 Earnings 表加總這個任務(kocmission)的分潤，
    # 不用 coupon.total_commission 這個快取計數欄位，避免兩邊資料不同步。
    # 要排除 status='cancelled'——這是訂單全額退款後被收回的分潤，
    # 不能算進 KOC 自己看到的總分潤裡，不然退貨後這個數字還是虛高。
    # 同一支查詢順便算「有效帶貨數量」（未被 cancelled 的分潤筆數），
    # 不用 coupon.usage_count——那個欄位是終身累計、退貨不會扣回去，
    # 廠商後台的優惠碼統計還在用它，這裡只另外算一份給戰報用，不動原欄位。
    earnings_summary = Earnings.objects.filter(
        kocmission=mission
    ).exclude(status='cancelled').aggregate(total=Sum('amount'), count=Count('earnings_id'))
    mission_commission = earnings_summary['total'] or 0
    valid_usage_count = earnings_summary['count'] or 0

    # 戰報 EPC = 這個任務累積分潤 / 短連結累積點擊數（見 koc_link_redirect）。
    # click_count 是功能上線後才開始累積的終身計數，上線前的舊優惠碼一律是 0，
    # 這裡顯示成 epc=0（而不是拿舊資料回溯估算），避免除以 0。
    click_count = coupon.click_count or 0
    epc = round(mission_commission / click_count, 2) if click_count else 0

    # 點擊走勢圖：KocLinkClickDaily 本身已經是按日聚合過的資料，不用再
    # TruncDate/annotate，直接照日期讀 click_count、比照 chart_data 補零即可。
    daily_clicks = KocLinkClickDaily.objects.filter(
        coupon=coupon,
        click_date__gte=start_date.date(),
    )
    clicks_dict = {row.click_date: row.click_count for row in daily_clicks}
    click_chart_data = []
    for i in range((now - start_date).days + 1):
        day = (start_date + timezone.timedelta(days=i)).date()
        click_chart_data.append({
            "x_label": day.strftime(label_format),
            "y_value": clicks_dict.get(day, 0),
        })

    return Response({
        "success": True,
        "err": "",
        "campaign_image": campaign_image,
        "campaign_name": campaign.name,
        "usage_count": valid_usage_count,
        "total_commision": mission_commission,
        "chart_data": chart_data,
        "click_count": click_count,
        "epc": epc,
        "click_chart_data": click_chart_data,
        # 階梯式月結分潤：這個任務本月的級距與升級進度
        "commission_tier": get_mission_tier_progress(mission),
    }, status=http_status.HTTP_200_OK)


# 戰報短連結：KOC 分享的是前端網址 /r/<優惠碼>（見 frontend RedirectKocLink），
# 前端落地後呼叫 koc_link_resolve 記錄點擊、拿到要去的商品頁路徑再換頁。
# 點擊會記在 coupon.click_count（終身累積）和 KocLinkClickDaily（近期走勢圖用的
# 每日拆分）。查無優惠碼、或活動查無商品時一律導去 /shop，不能讓這種公開分享的
# 連結顯示 404/500。回傳的是前端路徑（不含網域）。
def _resolve_koc_link_path(request, promotion_code):
    coupon = CouponNew.objects.select_related(
        'kocmission__application__campaign'
    ).filter(promotion_code__iexact=promotion_code.strip()).first()

    if not coupon:
        return '/shop'

    campaign = coupon.kocmission.application.campaign
    campaign_product = CampaignProduct.objects.filter(
        campaign=campaign
    ).select_related('product').first()

    if not campaign_product:
        return '/shop'

    # 社群平台幫忙產生預覽圖的機器人請求：一樣正常導轉，但不計入點擊數，
    # 避免 KOC 一貼出連結就被灌水一次點擊，拉低 EPC。
    user_agent = request.META.get('HTTP_USER_AGENT', '')
    if not is_probably_bot_click(user_agent):
        coupon.click_count = (coupon.click_count or 0) + 1
        coupon.save(update_fields=['click_count'])

        today = timezone.localdate()
        daily_row, _created = KocLinkClickDaily.objects.get_or_create(
            coupon=coupon, click_date=today
        )
        # 同一天同一組優惠碼有機會被短時間內大量點擊（貼文爆紅），這裡用
        # F() 做原子累加，避免 read-modify-write 在高並發下漏算。
        KocLinkClickDaily.objects.filter(pk=daily_row.pk).update(
            click_count=F('click_count') + 1
        )

    # ref：前端落地時記下是哪組優惠碼的連結，後續結帳/購買事件帶給 GA4 做歸因；
    # utm_*：讓 GA4 的流量來源報表也能直接看出是 KOC 推廣連結帶來的工作階段。
    query = urlencode({
        'koc_id': coupon.kocmission.koc_id,
        'ref': coupon.promotion_code,
        'utm_source': 'koc',
        'utm_medium': 'promo_link',
        'utm_campaign': campaign.campaign_id,
        'utm_content': coupon.promotion_code,
    })
    return f"/product/{campaign_product.product_id}?{query}"


# 前端 /r/<優惠碼> 落地頁呼叫：記錄點擊並回傳要換去的前端路徑
@api_view(['GET'])
@permission_classes([AllowAny])
def koc_link_resolve(request, promotion_code):
    return Response({'path': _resolve_koc_link_path(request, promotion_code)})


# 舊版分享出去的後端網址（<後端>/r/<優惠碼>/）：已經貼在社群上的連結還要能用，
# 一樣記點擊後 302 導去前端
@api_view(['GET'])
@permission_classes([AllowAny])
def koc_link_redirect(request, promotion_code):
    path = _resolve_koc_link_path(request, promotion_code)
    return HttpResponseRedirect(f"{settings.FRONTEND_BASE_URL}{path}")


# 一般使用者申請成為koc
@api_view(['POST'])
@permission_classes([AllowAny])
def koc_apply(request):
    serializer = KOCApplySerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            "success": False,
            "err": serializer_error_message(serializer.errors)
        }, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data

    try:
        user = User.objects.get(pk=data['user_id'])
    except User.DoesNotExist:
        return Response({
            "success": False,
            "err": "找不到對應的使用者"
        }, status=http_status.HTTP_404_NOT_FOUND)

    # 申請表單也能改 Email，一樣要驗證密碼，否則 token 被偷的人可以從這裡接管帳號
    previous_email = user.email
    email_was_changed = email_changed(previous_email, data.get('email'))
    if email_was_changed:
        denied = require_password(f"user:{user.user_id}", user.password, data.get('current_password'), '變更 Email')
        if denied:
            return denied

    # 如果有填 name 或 email，直接更新 User 表
    user_updated = False
    if data.get('name'):
        user.display_name = data['name']
        user_updated = True
    # Email 不在這裡直接變更：驗證碼寄到新信箱，輸入後才生效
    if email_was_changed and email_in_use(user, data['email']):
        return Response({
            "success": False,
            "err": "此電子郵件已被使用"
        }, status=http_status.HTTP_400_BAD_REQUEST)
    if user_updated:
        user.save()

    existing_koc = KOC.objects.filter(user=user).first()

    email_pending = None
    already_applied = existing_koc and existing_koc.approval_status in ['pending', 'approved']
    if email_was_changed and not already_applied:
        try:
            email_pending = start_email_change(user, user.display_name or user.name, data['email'])
        except Exception:
            logger.exception('變更 Email 驗證碼寄送失敗（user_id=%s）', user.user_id)
            return Response({
                "success": False,
                "err": "驗證碼寄送失敗，請稍後再試"
            }, status=http_status.HTTP_502_BAD_GATEWAY)

    if existing_koc:
        if existing_koc.approval_status in ['pending', 'approved']:
            status_display = '確認中' if existing_koc.approval_status == 'pending' else '已通過'
            return Response({
                "success": False,
                "err": f"您的申請目前狀態為「{status_display}」，無法重複申請"
            }, status=http_status.HTTP_400_BAD_REQUEST)

        elif existing_koc.approval_status == 'rejected':
            # 被拒絕過，允許重新申請
            existing_koc.fb_account = data.get('fb_account') or ''
            existing_koc.fb_url = data.get('fb_url') or ''
            existing_koc.ig_account = data.get('ig_account') or ''
            existing_koc.ig_url = data.get('ig_url') or ''
            existing_koc.threads_account = data.get('threads_account') or ''
            existing_koc.threads_url = data.get('threads_url') or ''
            existing_koc.approval_status = 'pending'
            existing_koc.reject_reason = None
            existing_koc.save()

            return Response({
                "success": True,
                "err": "",
                "email_pending": email_pending,
                "koc_id": existing_koc.koc_id,
                "message": "已重新提交申請，請等待確認"
            }, status=http_status.HTTP_200_OK)

    # 第一次申請
    koc = KOC.objects.create(
        user=user,
        fb_account=data.get('fb_account') or '',
        fb_url=data.get('fb_url') or '',
        ig_account=data.get('ig_account') or '',
        ig_url=data.get('ig_url') or '',
        threads_account=data.get('threads_account') or '',
        threads_url=data.get('threads_url') or '',
        bank_number='',
        bank_account='',
        address=None,
        approval_status='pending',
    )

    return Response({
        "success": True,
        "err": "",
        "email_pending": email_pending,
        "koc_id": koc.koc_id,
        "message": "申請已送出，請等待確認"
    }, status=http_status.HTTP_200_OK)


# ==============================================================================
# 聊天室
# ==============================================================================