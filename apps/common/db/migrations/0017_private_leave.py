from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0016_hr_people_access')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0017_private_leave.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0017_private_leave_down.sql').read_text(encoding='utf-8'),
    )]
