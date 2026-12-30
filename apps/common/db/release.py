"""Decides whether the version that is online can stay online while the database changes for the next one.

For a short time the old version works with the new tables. That is fine when something is only added. Everything that is not
known to be harmless needs a pause, so a new kind of change can never break the running version by surprise.
"""
import re

import sqlparse
from django.db import migrations
from django.db.migrations.executor import MigrationExecutor

NAME = r'(?:"[^"]+"|[\w.]+)'
CREATES_TABLE = re.compile(rf'CREATE TABLE (?:IF NOT EXISTS )?({NAME})', re.I)
ALTERS_TABLE = re.compile(rf'ALTER TABLE (?:IF EXISTS )?(?:ONLY )?({NAME}) (.+)', re.I | re.S)
INDEX_ON = re.compile(rf'CREATE UNIQUE INDEX .*? ON (?:ONLY )?({NAME})', re.I | re.S)
ONLY_ADDS = re.compile(r'(?:CREATE INDEX|CREATE FUNCTION|COMMENT ON|INSERT INTO)\b', re.I)
ADDS_COLUMN = re.compile(r'ADD COLUMN\b', re.I)
LOOSENS_COLUMN = re.compile(rf'ALTER (?:COLUMN )?{NAME} (?:DROP NOT NULL|SET DEFAULT)\b', re.I)


def statements(sql):
    parts = [sql] if isinstance(sql, str) else [part if isinstance(part, str) else part[0] for part in sql]
    for part in parts:
        for statement in sqlparse.split(sqlparse.format(part, strip_comments=True)):
            text = ' '.join(statement.split()).rstrip('; ')
            if text:
                yield text


def split_actions(text):
    """ADD COLUMN a numeric(4, 1), ADD COLUMN b text: a comma inside brackets or quotes does not end an action."""
    actions, start, depth, quote = [], 0, 0, None
    for place, sign in enumerate(text):
        if quote:
            quote = None if sign == quote else quote
        elif sign in '\'"':
            quote = sign
        elif sign in '()':
            depth += 1 if sign == '(' else -1
        elif sign == ',' and depth == 0:
            actions.append(text[start:place].strip())
            start = place + 1
    return [*actions, text[start:].strip()]


def without_text(action):
    return re.sub(r"'[^']*'", "''", action)


def is_harmless_action(action):
    if LOOSENS_COLUMN.match(action):
        return True
    # The old version does not fill the new column, so it needs a default or may be empty.
    plain = without_text(action)
    return bool(ADDS_COLUMN.match(plain)) and (not re.search(r'\bNOT NULL\b', plain, re.I) or bool(re.search(r'\bDEFAULT\b', plain, re.I)))


def risky_statement(sql):
    """The first statement that the running version may not survive, or None."""
    new_tables = set()
    for statement in statements(sql):
        if created := CREATES_TABLE.match(statement):
            new_tables.add(created[1].lower())
        elif altered := ALTERS_TABLE.match(statement):
            if altered[1].lower() not in new_tables and not all(map(is_harmless_action, split_actions(altered[2]))):
                return statement
        elif indexed := INDEX_ON.match(statement):
            if indexed[1].lower() not in new_tables:
                return statement
        elif not ONLY_ADDS.match(statement):
            return statement
    return None


def reason_to_pause(migration):
    """Why this migration cannot run while the old version is online, or None.

    A migration says so itself with keeps_old_version_working = True or False, when somebody checked it by hand.
    """
    checked = getattr(migration, 'keeps_old_version_working', None)
    if checked is not None:
        return None if checked else 'it says so itself'
    for operation in migration.operations:
        if not isinstance(operation, migrations.RunSQL):
            return f'{type(operation).__name__} cannot be checked'
        if risky := risky_statement(operation.sql):
            return risky if len(risky) <= 120 else f'{risky[:117]}...'
    return None


def reasons_to_pause(connection):
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f'{migration.app_label}.{migration.name}: {reason}' for migration, _ in plan if (reason := reason_to_pause(migration))]
