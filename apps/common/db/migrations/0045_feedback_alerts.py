from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    # Only a new column, which the old version ignores.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0044_saved_summaries')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0045_feedback_alerts.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0045_feedback_alerts_down.sql').read_text(encoding='utf-8'),
    )]
