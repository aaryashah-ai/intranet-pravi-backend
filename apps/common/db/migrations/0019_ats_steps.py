from pathlib import Path
from django.db import migrations

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema'


def keep_scheduling_with_super_admins(apps, schema_editor):
    """Everyone else needs a super admin to give them interview scheduling again. Each removal is audited."""
    from apps.common.db.queries import fetch_all
    from apps.common.services.audit import record_event
    for row in fetch_all("""DELETE FROM user_permissions up USING permissions p, users u
            WHERE p.id = up.permission_id AND u.id = up.user_id AND p.key = 'interviews.schedule'
            AND u.role <> 'super_admin' RETURNING up.user_id"""):
        record_event(actor_id=None, action='permission.revoked', entity='users', entity_id=row['user_id'],
                     old_value={'permission': 'interviews.schedule', 'enabled': True},
                     new_value={'permission': 'interviews.schedule', 'enabled': False})


class Migration(migrations.Migration):
    dependencies = [('database_schema', '0018_half_days_and_documents')]
    operations = [
        migrations.RunSQL(
            sql=(SCHEMA_DIR / '0019_ats_steps.sql').read_text(encoding='utf-8'),
            reverse_sql=(SCHEMA_DIR / '0019_ats_steps_down.sql').read_text(encoding='utf-8'),
        ),
        migrations.RunPython(keep_scheduling_with_super_admins, migrations.RunPython.noop),
    ]
