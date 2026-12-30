from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


def let_hr_schedule(apps, schema_editor):
    """HR accounts that exist already get the permission new ones start with. Each grant is audited."""
    from apps.common.db.queries import fetch_all
    from apps.common.services.audit import record_event
    for row in fetch_all("""INSERT INTO user_permissions (user_id, permission_id, granted_by)
            SELECT u.id, p.id, u.id FROM users u, permissions p WHERE u.role = 'hr' AND p.key = 'interviews.schedule'
            ON CONFLICT (user_id, permission_id) DO NOTHING RETURNING user_id"""):
        record_event(actor_id=None, action='permission.granted', entity='users', entity_id=row['user_id'],
                     old_value={'permission': 'interviews.schedule', 'enabled': False},
                     new_value={'permission': 'interviews.schedule', 'enabled': True})


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0021_pay_split')]
    operations = [
        migrations.RunSQL(
            sql=(SCHEMA_DIR / '0022_shortlisted_and_hr_scheduling.sql').read_text(encoding='utf-8'),
            reverse_sql=(SCHEMA_DIR / '0022_shortlisted_and_hr_scheduling_down.sql').read_text(encoding='utf-8'),
        ),
        migrations.RunPython(let_hr_schedule, migrations.RunPython.noop),
    ]
