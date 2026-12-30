from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0031_default_email_templates')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0032_super_admin_leave.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0032_super_admin_leave_down.sql').read_text(encoding='utf-8'),
    )]
