from pathlib import Path

from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"


class Migration(migrations.Migration):
    dependencies = [("database_schema", "0002_departments_and_audit")]
    operations = [migrations.RunSQL(
        sql=(SCHEMA_DIR / "0003_google_auth.sql").read_text(encoding="utf-8"),
        reverse_sql=(SCHEMA_DIR / "0003_google_auth_down.sql").read_text(encoding="utf-8"),
    )]
