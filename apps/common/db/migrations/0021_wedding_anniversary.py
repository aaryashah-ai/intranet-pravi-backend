from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0020_leave_withdrawals')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0021_wedding_anniversary.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0021_wedding_anniversary_down.sql').read_text(encoding='utf-8'),
    )]
