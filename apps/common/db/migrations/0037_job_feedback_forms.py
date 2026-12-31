from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    # It only adds a table, which the old version never reads.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0036_midday_starts_and_ends')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0037_job_feedback_forms.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0037_job_feedback_forms_down.sql').read_text(encoding='utf-8'),
    )]
