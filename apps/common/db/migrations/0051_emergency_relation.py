from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0050_feedback_email_times')]
    # Checked by hand: the version online cannot show a form that has the new question.
    keeps_old_version_working = False
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0051_emergency_relation.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0051_emergency_relation_down.sql').read_text(encoding='utf-8'),
    )]
