from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0021_wedding_anniversary')]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / '0022_documents_with_request.sql').read_text(encoding='utf-8'),
        reverse_sql=(SCHEMA_DIR / '0022_documents_with_request_down.sql').read_text(encoding='utf-8'),
    )]
