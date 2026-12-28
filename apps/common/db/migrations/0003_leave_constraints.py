from pathlib import Path
import re

from django.db import migrations


SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"


def split_sql_statements(script: str) -> list[str]:
    """Split SQL statements on top-level semicolons, respecting $$ dollar-quoted blocks."""
    cleaned = re.sub(r"--[^\r\n]*", "", script)
    statements: list[str] = []
    buffer: list[str] = []
    in_dollar_quote = False
    i = 0
    length = len(cleaned)

    while i < length:
        if cleaned[i : i + 2] == "$$":
            in_dollar_quote = not in_dollar_quote
            buffer.append("$$")
            i += 2
            continue
        char = cleaned[i]
        if char == ";" and not in_dollar_quote:
            stmt = "".join(buffer).strip()
            if stmt:
                statements.append(stmt)
            buffer = []
            i += 1
            continue
        buffer.append(char)
        i += 1

    trailing = "".join(buffer).strip()
    if trailing:
        statements.append(trailing)
    return statements


def execute_sql_file(schema_editor, path: Path) -> None:
    statements = split_sql_statements(path.read_text(encoding="utf-8"))
    with schema_editor.connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


def apply_leave_constraints(apps, schema_editor) -> None:
    execute_sql_file(schema_editor, SCHEMA_DIR / "0003_leave_constraints.sql")


def revert_leave_constraints(apps, schema_editor) -> None:
    execute_sql_file(schema_editor, SCHEMA_DIR / "0003_leave_constraints_down.sql")


class Migration(migrations.Migration):
    dependencies = [("database_schema", "0002_departments_and_audit")]
    operations = [migrations.RunPython(apply_leave_constraints, revert_leave_constraints)]
