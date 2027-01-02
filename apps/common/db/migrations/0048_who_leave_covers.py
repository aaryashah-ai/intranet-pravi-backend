from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0047_leave_policy_2027')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0048_who_leave_covers.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0048_who_leave_covers_down.sql').read_text(encoding='utf-8'),
    )]
