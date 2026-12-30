from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0025_custom_roles')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0026_leave_types_and_unpaid.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0026_leave_types_and_unpaid_down.sql').read_text(encoding='utf-8'),
    )]
