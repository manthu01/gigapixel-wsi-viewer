from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_annotation"),
    ]

    operations = [
        migrations.AddField(
            model_name="annotation",
            name="owner_sid",
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True),
        ),
    ]
