from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0003_google_auth')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0004_recruitment_intake.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0004_recruitment_intake_down.sql').read_text(encoding='utf-8'),
    )]
