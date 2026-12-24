from django.db import migrations, models


class Migration(migrations.Migration):
    """Replace the publication date, a text in many formats, with the year as a number."""

    dependencies = [
        ("catalog", "0004_book_isbn_required"),
    ]

    operations = [
        migrations.AddField(
            model_name="book",
            name="year",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.RunSQL(
            r"UPDATE catalog_book SET year = substring(published from '1[4-9]\d\d|20\d\d')::smallint",
            "UPDATE catalog_book SET published = coalesce(year::text, '')",
        ),
        migrations.RemoveField(model_name="book", name="published"),
    ]
