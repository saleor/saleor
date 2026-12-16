from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("site", "0052_sitesettings_allow_storefront_traffic"),
    ]

    operations = [
        migrations.AddField(
            model_name="sitesettings",
            name="default_content_language",
            field=models.CharField(
                blank=True, choices=settings.LANGUAGES, max_length=35, null=True
            ),
        ),
    ]
