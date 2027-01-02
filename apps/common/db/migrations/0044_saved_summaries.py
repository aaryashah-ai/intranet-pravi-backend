from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    # Only a new table, which the old version ignores.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0043_crud_permissions')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0044_saved_summaries.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0044_saved_summaries_down.sql').read_text(encoding='utf-8'),
    )]
