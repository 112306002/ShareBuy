from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0095_product_option_cost"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="quantity_prices",
            field=models.JSONField(blank=True, db_column="quantity_prices", default=list),
        ),
    ]
