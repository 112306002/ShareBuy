"""
活動提前結束申請：廠商不能自己下架，要填理由送平台審核，核准後才下架（見 models.CampaignEndRequest）。
下架的效果（任務移到已結案、優惠碼停用、通知 KOC）在 vendor.end_campaign_early。
"""
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.models import AdminAuditLogs, CampaignEndRequest, Campaigns, Vendor
from api.notifications import create_notification
from api.views.constants import (
    CAMPAIGN_PENDING_DISCOUNT, VENDOR_CAMPAIGN_TERMS, VENDOR_CAMPAIGN_TERMS_TITLE, VENDOR_CAMPAIGN_TERMS_VERSION,
)

END_REASON_MIN = 10
END_REASON_MAX = 500
END_STATUS_LABELS = {'pending': '待確認', 'approved': '已核准', 'rejected': '已退回'}
ENDABLE_STATUSES = ('active', CAMPAIGN_PENDING_DISCOUNT)


def serialize_end_request(req):
    if not req:
        return None
    return {
        'request_id': req.request_id,
        'status': req.status,
        'status_label': END_STATUS_LABELS.get(req.status, req.status),
        'reason': req.reason,
        'review_note': req.review_note or '',
        'created_at': req.created_at,
        'reviewed_at': req.reviewed_at,
    }


def latest_end_requests(campaign_ids):
    """每個活動最新一筆申請，給廠商活動列表顯示用"""
    latest = {}
    for req in CampaignEndRequest.objects.filter(campaign_id__in=campaign_ids).order_by('created_at'):
        latest[req.campaign_id] = req
    return latest


@api_view(['GET'])
@permission_classes([AllowAny])
def vendor_campaign_terms(request):
    """廠商送出活動前要同意的《活動合作條款》"""
    return Response({
        'success': True,
        'err': '',
        'version': VENDOR_CAMPAIGN_TERMS_VERSION,
        'title': VENDOR_CAMPAIGN_TERMS_TITLE,
        'items': VENDOR_CAMPAIGN_TERMS,
    })


@api_view(['POST'])
@permission_classes([AllowAny])
def vendor_campaign_end_request(request):
    """
    廠商申請提前結束活動
    URL: /vendor/campaign/endRequest  {vendor_id, campaign_id, reason}
    """
    reason = (request.data.get('reason') or '').strip()
    if not END_REASON_MIN <= len(reason) <= END_REASON_MAX:
        return Response({
            'success': False,
            'err': f'請填寫提前結束的理由（{END_REASON_MIN}～{END_REASON_MAX} 個字），平台會依此審核',
        }, status=status.HTTP_400_BAD_REQUEST)

    vendor = Vendor.objects.filter(vendor_id=request.data.get('vendor_id')).first()
    if not vendor:
        return Response({'success': False, 'err': 'Vendor not found'}, status=status.HTTP_404_NOT_FOUND)

    with transaction.atomic():
        campaign = (
            Campaigns.objects.select_for_update()
            .filter(campaign_id=request.data.get('campaign_id'), vendor=vendor).first()
        )
        if not campaign:
            return Response({'success': False, 'err': '找不到這個活動'}, status=status.HTTP_404_NOT_FOUND)
        if campaign.status not in ENDABLE_STATUSES:
            return Response({'success': False, 'err': '只有進行中的活動可以申請提前結束'}, status=status.HTTP_400_BAD_REQUEST)
        if CampaignEndRequest.objects.filter(campaign=campaign, status='pending').exists():
            return Response({'success': False, 'err': '這個活動已經有提前結束申請在確認中'}, status=status.HTTP_400_BAD_REQUEST)
        req = CampaignEndRequest.objects.create(campaign=campaign, vendor=vendor, reason=reason)

    return Response({
        'success': True,
        'err': '',
        'campaign_id': str(campaign.campaign_id),
        'end_request': serialize_end_request(req),
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([AllowAny])
def admin_campaign_end_list(request):
    """
    平台查看提前結束申請
    URL: /platform/campaign/endRequests?status=pending|approved|rejected|all
    """
    from api.views.platform import CATALOG_ADMIN_ROLES, require_admin_role

    _, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='query')
    if err:
        return err
    status_filter = (request.query_params.get('status') or 'pending').strip()
    qs = CampaignEndRequest.objects.select_related('campaign', 'vendor', 'reviewed_by')
    if status_filter != 'all':
        if status_filter not in END_STATUS_LABELS:
            return Response({'success': False, 'err': 'status 必須是 pending、approved、rejected 或 all'},
                            status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(status=status_filter)
    qs = qs.order_by('created_at' if status_filter == 'pending' else '-created_at')

    rows = []
    for req in qs[:200]:
        row = serialize_end_request(req)
        row.update({
            'campaign_id': str(req.campaign_id),
            'campaign_name': req.campaign.name,
            'campaign_status': req.campaign.status,
            'campaign_end_date': req.campaign.end_date,
            'vendor_id': req.vendor_id,
            'vendor_name': req.vendor.company_name,
            'reviewed_by': req.reviewed_by.name if req.reviewed_by else '',
        })
        rows.append(row)
    return Response({
        'success': True,
        'err': '',
        'pending_count': CampaignEndRequest.objects.filter(status='pending').count(),
        'requests': rows,
    })


@api_view(['POST'])
@permission_classes([AllowAny])
def admin_campaign_end_review(request):
    """
    平台審核提前結束申請，核准就下架活動
    URL: /platform/campaign/endRequests/review  {Admin_id, request_id, action: approve|reject, review_note}
    """
    from api.views.platform import CATALOG_ADMIN_ROLES, require_admin_role
    from api.views.vendor import end_campaign_early

    admin_obj, err = require_admin_role(request, CATALOG_ADMIN_ROLES, source='data')
    if err:
        return err
    action = request.data.get('action')
    review_note = (request.data.get('review_note') or '').strip()
    if action not in ('approve', 'reject'):
        return Response({'success': False, 'err': 'action 必須是 approve 或 reject'}, status=status.HTTP_400_BAD_REQUEST)
    if action == 'reject' and not review_note:
        return Response({'success': False, 'err': '退回申請時請填寫退回理由，會通知廠商'}, status=status.HTTP_400_BAD_REQUEST)

    moved = 0
    with transaction.atomic():
        req = (
            CampaignEndRequest.objects.select_for_update().select_related('campaign', 'vendor')
            .filter(request_id=request.data.get('request_id')).first()
        )
        if not req:
            return Response({'success': False, 'err': '找不到這筆申請'}, status=status.HTTP_404_NOT_FOUND)
        if req.status != 'pending':
            return Response({'success': False, 'err': f'這筆申請{END_STATUS_LABELS.get(req.status, req.status)}，不能再審核'},
                            status=status.HTTP_400_BAD_REQUEST)
        campaign = Campaigns.objects.select_for_update().get(pk=req.campaign_id)
        if action == 'approve':
            if campaign.status not in ENDABLE_STATUSES:
                return Response({'success': False, 'err': '活動已經不是進行中，不需要提前結束'}, status=status.HTTP_400_BAD_REQUEST)
            moved = end_campaign_early(campaign)

        req.status = 'approved' if action == 'approve' else 'rejected'
        req.review_note = review_note
        req.reviewed_by = admin_obj
        req.reviewed_at = timezone.now()
        req.save(update_fields=['status', 'review_note', 'reviewed_by', 'reviewed_at'])
        AdminAuditLogs.objects.create(
            admin_id=admin_obj,
            action_type='approve_campaign_end' if action == 'approve' else 'reject_campaign_end',
            vendor=req.vendor,
            action_reason=f'活動「{campaign.name}」｜廠商理由：{req.reason}' + (f'｜備註：{review_note}' if review_note else ''),
        )

    note = f'平台備註：{review_note}' if review_note else ''
    create_notification(
        vendor=req.vendor,
        category='koc',
        title='活動提前結束申請已核准' if action == 'approve' else '活動提前結束申請未通過',
        body=(f'活動「{campaign.name}」已提前結束，優惠碼即日起失效；結束前成立的訂單仍須照常出貨。{note}'
              if action == 'approve' else f'活動「{campaign.name}」維持進行。{note}'),
        reference_type='vendor_campaign',
        reference_id=str(campaign.campaign_id),
    )
    return Response({
        'success': True,
        'err': '',
        'end_request': serialize_end_request(req),
        'campaign_status': campaign.status,
        'moved_mission_count': moved,
    })
