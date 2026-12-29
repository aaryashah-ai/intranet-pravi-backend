from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0011_message_delivery_and_leave')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0012_leave_types.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0012_leave_types_down.sql').read_text(encoding='utf-8'),
    )]
