from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0037_job_feedback_forms')]
    # Checked by hand: the policies are only on new tables and the new columns of users have defaults, so the version that is online does not notice.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0038_onboarding.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0038_onboarding_down.sql').read_text(encoding='utf-8'),
    )]
