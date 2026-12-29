from django.db import migrations


class Migration(migrations.Migration):
    """
    Migration file that restored the alternative words entered in v1.

    The restore read from the tables of the removed ``cms`` app (v1), so it is
    kept as an empty migration: databases that applied it already have the
    alternative words, and fresh databases never had any v1 data to restore.
    """

    dependencies = [
        ("cmsv2", "0041_unitwordrelation_image_source_word_image_source"),
    ]

    operations: list[migrations.operations.base.Operation] = []
