from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0039_hr_edits_email_templates')]
    # Checked by hand: the version online still fills section, audience and is_experienced, and every new column has a default or may be empty.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0040_onboarding_form_templates.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0040_onboarding_form_templates_down.sql').read_text(encoding='utf-8'),
    )]
