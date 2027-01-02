from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0038_onboarding')]
    # Only adds an access that the version online knows already.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0039_hr_edits_email_templates.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0039_hr_edits_email_templates_down.sql').read_text(encoding='utf-8'),
    )]
