from django.contrib.postgres.indexes import BTreeIndex
from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("product", "0218_productvariantchannellisting_publication_window"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="productvariantchannellisting",
            index=BTreeIndex(
                condition=models.Q(
                    ("published_at__isnull", False),
                    models.Q(
                        ("last_notification_scheduled_at__isnull", True),
                        (
                            "last_notification_scheduled_at__lt",
                            models.F("published_at"),
                        ),
                        _connector="OR",
                    ),
                ),
                fields=["published_at"],
                name="variant_listing_pub_pending",
            ),
        ),
        AddIndexConcurrently(
            model_name="productvariantchannellisting",
            index=BTreeIndex(
                condition=models.Q(
                    ("unpublished_at__isnull", False),
                    models.Q(
                        ("last_notification_scheduled_at__isnull", True),
                        (
                            "last_notification_scheduled_at__lt",
                            models.F("unpublished_at"),
                        ),
                        _connector="OR",
                    ),
                ),
                fields=["unpublished_at"],
                name="variant_listing_unpub_pending",
            ),
        ),
    ]
