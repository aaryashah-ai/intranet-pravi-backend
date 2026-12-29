from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0013_team_settings')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0014_birthday_credit.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0014_birthday_credit_down.sql').read_text(encoding='utf-8'),
    )]
