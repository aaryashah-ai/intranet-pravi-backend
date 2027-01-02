from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0045_feedback_alerts')]
    # Checked by hand: it only lets more people read, so the version online works as before.
    keeps_old_version_working = True
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0046_copied_see_leave_documents.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0046_copied_see_leave_documents_down.sql').read_text(encoding='utf-8'),
    )]
