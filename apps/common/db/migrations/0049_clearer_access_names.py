from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0048_who_leave_covers')]
    # Checked by hand: only names that are shown change, so the version online works as before.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0049_clearer_access_names.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0049_clearer_access_names_down.sql').read_text(encoding='utf-8'),
    )]
