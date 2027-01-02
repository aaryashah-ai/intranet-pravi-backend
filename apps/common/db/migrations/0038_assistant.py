from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    # Only new tables and two new permissions, which the old version ignores.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0037_job_feedback_forms')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0038_assistant.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0038_assistant_down.sql').read_text(encoding='utf-8'),
    )]
