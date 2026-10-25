from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0080_supportmessage_admin_reply_topic"),
    ]

    operations = [
        migrations.AddField(
            model_name="campaigns",
            name="review_mode",
            field=models.CharField(
                choices=[("vendor", "廠商審核"), ("platform", "平台審核（自動通過）")],
                db_column="review_mode",
                default="vendor",
                max_length=10,
            ),
        ),
    ]
