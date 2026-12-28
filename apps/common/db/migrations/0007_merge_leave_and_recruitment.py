"""Join the independent leave and recruitment migration histories."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('database_schema', '0003_leave_constraints'),
        ('database_schema', '0006_interviews'),
    ]

    operations = []
