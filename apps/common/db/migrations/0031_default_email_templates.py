from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0030_shortlisted_and_hr_scheduling')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0031_default_email_templates.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0031_default_email_templates_down.sql').read_text(encoding='utf-8'),
    )]
