from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0009_data_protection')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0010_row_level_security.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0010_row_level_security_down.sql').read_text(encoding='utf-8'),
    )]
