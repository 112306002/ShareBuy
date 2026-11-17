"""廠商管理：廠商列表、詳細資料、審核"""
import logging


from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from api.models import (
    Vendor,
    VendorWallet,
    Campaigns,
    Admins,
    AdminAuditLogs,
)

from api.emails import send_vendor_approval_email
from api.shipping_fee import SHIPPING_FEE_PAYER_CHOICES, SHIPPING_FEE_PAYERS
from ._roles import (
    REVIEW_ADMIN_ROLES, VENDOR_LIST_ADMIN_ROLES, admin_role_required, reject_unless_review_admin, require_admin_role,
)

logger = logging.getLogger(__name__)


# ==============================================================================
# Platform Admin - 查看廠商列表
# GET /platform_admin/vendors
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(VENDOR_LIST_ADMIN_ROLES)
def admin_vendor_list(request):
    vendor_id = request.query_params.get('Vendor_id')
    company_name = request.query_params.get('Company_name')
    email = request.query_params.get('Email')
    vendor_status = request.query_params.get('Status')

    vendors = Vendor.objects.all().order_by('-created_at')

    if vendor_id:
        vendors = vendors.filter(vendor_id=vendor_id)

    if company_name:
        vendors = vendors.filter(company_name__icontains=company_name)

    if email:
        vendors = vendors.filter(email__icontains=email)

    if vendor_status:
        vendors = vendors.filter(status=vendor_status)

    data = []

    for vendor in vendors:
        data.append({
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Shipping_fee_payer": vendor.shipping_fee_payer,
            "Created_at": vendor.created_at,
        })

    return Response({
        "success": True,
        "err": "",
        "total": len(data),
        "vendors": data,

    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 查看廠商詳細資料
# GET /platform_admin/vendor/detail?Vendor_id=1
# ==============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@admin_role_required(REVIEW_ADMIN_ROLES)
def admin_vendor_detail(request):
    vendor_id = request.query_params.get('Vendor_id')

    if not vendor_id:
        return Response({
            "success": False,
            "err": "Vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 查廠商錢包
    wallet = None

    try:
        vendor_wallet = VendorWallet.objects.get(vendor=vendor)
        wallet = {
            "Wallet_id": vendor_wallet.id,
            "Vendor_id": vendor.vendor_id,
            "Balance_available": vendor_wallet.balance_available,
            "Balance_frozen": vendor_wallet.balance_frozen,
            "Updated_at": vendor_wallet.updated_at,
        }
    except VendorWallet.DoesNotExist:
        wallet = None

    # 查廠商活動
    # 注意：Campaigns.vendor_id 是 CharField，Vendor.vendor_id 是 AutoField
    campaigns = Campaigns.objects.filter(
        vendor_id=str(vendor.vendor_id)
    ).order_by('-start_date')

    campaign_data = []

    for campaign in campaigns:
        campaign_data.append({
            "Campaign_id": campaign.campaign_id,
            "Vendor_id": campaign.vendor_id,
            "Name": campaign.name,
            "Description": campaign.description,
            "Reward_type": campaign.reward_type,
            "Start_date": campaign.start_date,
            "End_date": campaign.end_date,
            "Status": campaign.status,
        })

    return Response({
        "success": True,
        "vendor": {
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Shipping_fee_payer": vendor.shipping_fee_payer,
            "Created_at": vendor.created_at,
        },
        "wallet": wallet,
        "campaigns": campaign_data
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 審核廠商申請
# PATCH /platform_admin/vendor/review
# ==============================================================================

@api_view(['PATCH'])
@permission_classes([AllowAny])
def admin_vendor_review(request):
    admin_id = request.data.get('Admin_id')
    vendor_id = request.data.get('Vendor_id')
    review_status = request.data.get('Status')
    action_reason = request.data.get('Action_reason')

    if not admin_id:
        return Response({
            "success": False,
            "err": "Admin_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not vendor_id:
        return Response({
            "success": False,
            "err": "Vendor_id is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    if not review_status:
        return Response({
            "success": False,
            "err": "Status is required"
        }, status=status.HTTP_400_BAD_REQUEST)

    allowed_status = ["pending", "approved", "rejected"]

    if review_status not in allowed_status:
        return Response({
            "success": False,
            "err": "Status must be pending, approved, or rejected"
        }, status=status.HTTP_400_BAD_REQUEST)

    try:
        admin_obj = Admins.objects.get(admin_id=admin_id)
    except Admins.DoesNotExist:
        return Response({
            "success": False,
            "err": "Admin not found"
        }, status=status.HTTP_404_NOT_FOUND)

    role_err = reject_unless_review_admin(admin_obj)
    if role_err:
        return role_err

    try:
        vendor = Vendor.objects.get(vendor_id=vendor_id)
    except Vendor.DoesNotExist:
        return Response({
            "success": False,
            "err": "Vendor not found"
        }, status=status.HTTP_404_NOT_FOUND)

    # 更新廠商審核狀態
    vendor.status = review_status
    vendor.save()

    # 自動新增管理員操作紀錄
    if review_status == "approved":
        audit_action_type = "approve_vendor"
    elif review_status == "rejected":
        audit_action_type = "reject_vendor"
    else:
        audit_action_type = "review_vendor"

    audit_log = AdminAuditLogs.objects.create(
        admin_id=admin_obj,
        action_type=audit_action_type,
        vendor=vendor,
        action_reason=action_reason
    )

    # 寄送審核通過通知信；寄信失敗不影響審核結果，只記錄下來
    if review_status == "approved":
        try:
            send_vendor_approval_email(vendor)
        except Exception as email_error:
            logger.warning(f"寄送廠商審核通過通知信失敗（vendor_id={vendor.vendor_id}）: {email_error}")

    return Response({
        "success": True,
        "vendor": {
            "Vendor_id": vendor.vendor_id,
            "Company_name": vendor.company_name,
            "Contact_name": vendor.contact_name,
            "Email": vendor.email,
            "Tax_ID": vendor.tax_id,
            "Status": vendor.status,
            "Created_at": vendor.created_at,
        },
        "audit_log": {
            "Log_id": audit_log.log_id,
            "Admin_id": audit_log.admin_id.admin_id,
            "Action_type": audit_log.action_type,
            "Vendor_id": audit_log.vendor_id,
            "Action_reason": audit_log.action_reason,
            "Created_at": audit_log.created_at,
        }
    }, status=status.HTTP_200_OK)


# ==============================================================================
# Platform Admin - 設定廠商的出貨運費由誰付
# POST /platform/vendor/shippingFeePayer  {Admin_id, Vendor_id, shipping_fee_payer: consumer|vendor}
# 廠商自己也能在設定頁改（vendor/profile/update），規則見 api/shipping_fee.py
# ==============================================================================

@api_view(['POST'])
@permission_classes([AllowAny])
def admin_vendor_set_shipping_fee_payer(request):
    # 能看廠商列表的角色（super_admin／reviewer／catalog）都能改：審核時談好的條件、上架時談的價格都會牽涉運費
    admin_obj, err = require_admin_role(request, VENDOR_LIST_ADMIN_ROLES, source='data')
    if err:
        return err

    payer = request.data.get('shipping_fee_payer')
    if payer not in SHIPPING_FEE_PAYERS:
        return Response({
            "success": False,
            "err": "shipping_fee_payer 只能是 consumer（消費者付）或 vendor（廠商付）"
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=request.data.get('Vendor_id')).first()
    if not vendor:
        return Response({"success": False, "err": "Vendor not found"}, status=status.HTTP_404_NOT_FOUND)

    previous = vendor.shipping_fee_payer
    if previous != payer:
        vendor.shipping_fee_payer = payer
        vendor.save(update_fields=['shipping_fee_payer'])
        labels = dict(SHIPPING_FEE_PAYER_CHOICES)
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='update_vendor_shipping_fee_payer',
            vendor=vendor,
            action_reason=f'廠商「{vendor.company_name}」運費：{labels.get(previous, previous)} → {labels[payer]}',
        )

    return Response({
        "success": True,
        "err": "",
        "shipping_fee_payer": vendor.shipping_fee_payer,
    }, status=status.HTTP_200_OK)
