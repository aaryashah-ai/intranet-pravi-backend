from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0012_leave_types')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0013_team_settings.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0013_team_settings_down.sql').read_text(encoding='utf-8'),
    )]
