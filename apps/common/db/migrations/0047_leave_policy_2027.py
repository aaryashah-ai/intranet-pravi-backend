from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0046_copied_see_leave_documents')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0047_leave_policy_2027.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0047_leave_policy_2027_down.sql').read_text(encoding='utf-8'),
    )]
