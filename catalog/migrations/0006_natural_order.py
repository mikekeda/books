from django.contrib.postgres.operations import CreateCollation
from django.db import migrations


class Migration(migrations.Migration):
    """An alphabetical order in which volume 2 comes before volume 10."""

    dependencies = [
        ("catalog", "0005_book_year"),
    ]

    operations = [
        CreateCollation("natural_order", provider="icu", locale="und-u-kn"),
    ]
