from django.db import migrations

#: The tables of the removed ``cms`` app (v1). The many-to-many tables come
#: first, so the tables they point to can be dropped without ``CASCADE``.
CMS_V1_TABLES = (
    "cms_trainingset_discipline",
    "cms_trainingset_documents",
    "cms_alternativeword",
    "cms_documentimage",
    "cms_feedback",
    "cms_groupapikey",
    "cms_sponsor",
    "cms_trainingset",
    "cms_document",
    "cms_discipline",
)


def remove_cms_v1(apps, schema_editor):
    """
    Remove everything the ``cms`` app (v1) left in the database: its tables,
    the ``icon`` column it added to ``auth_group``, its content types (and with
    them its permissions) and its entries in the migration history.

    Everything is checked for existence first, so the migration also runs on
    databases that never had the ``cms`` app installed.

    :param apps: The configuration of installed applications
    :type apps: ~django.apps.registry.Apps

    :param schema_editor: The database abstraction layer that creates actual SQL code
    :type schema_editor: ~django.db.backends.base.schema.BaseDatabaseSchemaEditor
    """
    connection = schema_editor.connection
    quote_name = schema_editor.quote_name
    with connection.cursor() as cursor:
        existing_tables = set(connection.introspection.table_names(cursor))
        for table in CMS_V1_TABLES:
            if table in existing_tables:
                schema_editor.execute(f"DROP TABLE {quote_name(table)}")

        group_columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, "auth_group"
            )
        }
        if "icon" in group_columns:
            schema_editor.execute(
                f"ALTER TABLE {quote_name('auth_group')} DROP COLUMN {quote_name('icon')}"
            )

        if "django_migrations" in existing_tables:
            schema_editor.execute(
                f"DELETE FROM {quote_name('django_migrations')} WHERE {quote_name('app')} = %s",
                ["cms"],
            )

    # Deleting the content types also deletes their permissions (and with
    # them the assignments to users and groups).
    ContentType = apps.get_model("contenttypes", "ContentType")
    ContentType.objects.filter(app_label="cms").delete()


class Migration(migrations.Migration):
    """
    Migration file to remove the leftovers of the ``cms`` app (v1).
    """

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("cmsv2", "0057_image_prompt_used_at_on_save"),
    ]

    operations = [
        # Not reversible: the v1 data is gone for good.
        migrations.RunPython(remove_cms_v1, migrations.RunPython.noop),
    ]
