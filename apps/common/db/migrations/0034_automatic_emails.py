from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0033_every_leave_type_changes')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0034_automatic_emails.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0034_automatic_emails_down.sql').read_text(encoding='utf-8'),
    )]
