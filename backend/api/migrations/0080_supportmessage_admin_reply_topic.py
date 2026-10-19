"""
客服聊天改成依訂單／任務／活動分頁：以前客服的回覆不帶主題（延續前一則訊息的主題），
現在每則訊息都要屬於某個分頁，所以把舊的客服回覆補上「它前面最近一則對方訊息」的主題。
"""
from django.db import migrations

TOPIC_FIELDS = ('topic_type', 'kocmission_id', 'campaign_id', 'order_id')


def assign_admin_reply_topics(apps, schema_editor):
    SupportMessage = apps.get_model('api', 'SupportMessage')
    room_ids = SupportMessage.objects.filter(sender_role='admin').values_list('room_id', flat=True).distinct()
    for room_id in room_ids:
        current = None
        for message in SupportMessage.objects.filter(room_id=room_id).order_by('created_at', 'message_id'):
            if message.sender_role != 'admin':
                current = {field: getattr(message, field) for field in TOPIC_FIELDS}
                continue
            if current and current['topic_type'] and not message.topic_type:
                SupportMessage.objects.filter(message_id=message.message_id).update(**current)


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0079_supportmessage_topic'),
    ]

    operations = [
        migrations.RunPython(assign_admin_reply_topics, migrations.RunPython.noop),
    ]
