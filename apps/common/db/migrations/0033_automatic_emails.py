from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0032_super_admin_leave')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0033_automatic_emails.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0033_automatic_emails_down.sql').read_text(encoding='utf-8'),
    )]
