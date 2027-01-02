"""Lists accounts and created roles whose old permissions do not match their new ones. It should list none.

Only while both kinds exist: the version before this one still asks for the old permissions. See docs/CRUD_ACCESS_PLAN.md.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.common import permissions as P
from apps.common.db.queries import fetch_all


class Command(BaseCommand):
    help = 'Compare the old permissions with the new ones for every account and created role.'

    def handle(self, *args, **options):
        wrong = 0
        for table, column in (('user_permissions', 'user_id'), ('role_permissions', 'role_id')):
            for row in fetch_all(f"""SELECT h.{column} AS id, array_agg(p.key) AS keys FROM {table} h
                    JOIN permissions p ON p.id = h.permission_id GROUP BY h.{column} ORDER BY 1"""):
                held = set(row['keys'])
                # An old one without all its parts would give the previous version more than this one gives.
                more = (held & P.OLD) - (P.with_old(held - P.OLD) & P.OLD)
                less = (P.with_old(held - P.OLD) & P.OLD) - held
                if 'leave.manage' in held:  # It always showed the balances, also without leave.view.
                    less.discard('leave.view')
                if more or less:
                    wrong += 1
                    self.stdout.write(f"{column} {row['id']}: too much {sorted(more)}, missing {sorted(less)}")
        if wrong:
            raise CommandError(f'{wrong} do not match')
        self.stdout.write('Old and new permissions match.')
