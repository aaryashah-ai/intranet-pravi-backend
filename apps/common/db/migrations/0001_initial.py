from pathlib import Path
import re

from django.db import migrations


SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"


def execute_sql_file(schema_editor, path: Path) -> None:
    script = re.sub(r"--[^\r\n]*", "", path.read_text(encoding="utf-8"))
    statements = (part.strip() for part in script.split(";"))
    with schema_editor.connection.cursor() as cursor:
        for statement in statements:
            if statement:
                cursor.execute(statement)


def create_schema(apps, schema_editor) -> None:
    execute_sql_file(schema_editor, SCHEMA_DIR / "0001_initial.sql")


def drop_schema(apps, schema_editor) -> None:
    execute_sql_file(schema_editor, SCHEMA_DIR / "0001_initial_down.sql")


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [migrations.RunPython(create_schema, drop_schema)]
