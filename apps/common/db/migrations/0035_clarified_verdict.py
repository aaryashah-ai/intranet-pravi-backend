from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    # It only allows one more value, which the old version never writes.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0034_automatic_emails')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0035_clarified_verdict.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0035_clarified_verdict_down.sql').read_text(encoding='utf-8'),
    )]
