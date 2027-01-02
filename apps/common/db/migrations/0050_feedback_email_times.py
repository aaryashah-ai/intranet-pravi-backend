from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0049_clearer_access_names')]
    # Checked by hand: only new columns, which the version online does not read.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0050_feedback_email_times.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0050_feedback_email_times_down.sql').read_text(encoding='utf-8'),
    )]
