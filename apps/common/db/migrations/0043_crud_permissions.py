from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


def record_the_split(apps, schema_editor):
    """One audit event for each person and created role, with what they held and what that is now."""
    from apps.common.db.queries import fetch_all
    from apps.common.services.audit import record_event
    for table, link, column, entity in (('user_permissions', 'up.user_id', 'up.user_id', 'users'),
                                        ('role_permissions', 'up.role_id', 'up.role_id', 'roles')):
        for row in fetch_all(f"""SELECT {link} AS id,
                array_agg(p.key ORDER BY p.key) FILTER (WHERE p.is_old) AS old,
                array_agg(p.key ORDER BY p.key) FILTER (WHERE NOT p.is_old) AS new
                FROM {table} AS up JOIN permissions AS p ON p.id = up.permission_id GROUP BY {column} ORDER BY 1"""):
            record_event(actor_id=None, action='permissions.split', entity=entity, entity_id=row['id'],
                         old_value={'permissions': row['old'] or []}, new_value={'permissions': row['new'] or []})


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0042_microsoft_identities')]
    # Checked by hand: everybody gets the new permissions beside the old ones, so the version online sees no difference.
    keeps_old_version_working = True
    operations = [
        migrations.RunSQL(
            sql=(SCHEMA_DIR / '0043_crud_permissions.sql').read_text(encoding='utf-8'),
            reverse_sql=(SCHEMA_DIR / '0043_crud_permissions_down.sql').read_text(encoding='utf-8'),
        ),
        migrations.RunPython(record_the_split, migrations.RunPython.noop),
    ]
