from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0022_documents_with_request')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0023_leave_schedule.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0023_leave_schedule_down.sql').read_text(encoding='utf-8'),
    )]
