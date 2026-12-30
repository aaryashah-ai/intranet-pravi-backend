from io import StringIO

import pytest
from django.core.management import call_command
from django.db import migrations
from django.db.migrations.loader import MigrationLoader

from apps.common.db.release import reason_to_pause, risky_statement


@pytest.mark.parametrize('sql', [
    '',
    '-- DROP TABLE users;\nCREATE TABLE notes (id uuid PRIMARY KEY); CREATE UNIQUE INDEX notes_uq ON notes (id);',
    'CREATE TABLE notes (id uuid); ALTER TABLE notes ENABLE ROW LEVEL SECURITY, ADD CONSTRAINT x CHECK (id IS NOT NULL);',
    'ALTER TABLE jobs ADD COLUMN days numeric(4, 1), ADD COLUMN kind text NOT NULL DEFAULT \'a, b\';',
    "ALTER TABLE jobs ADD COLUMN kind text CHECK (kind IN ('a', 'b'));",
    'ALTER TABLE jobs ALTER COLUMN created_by DROP NOT NULL, ALTER COLUMN kind SET DEFAULT 1;',
    'CREATE INDEX jobs_idx ON jobs (id); COMMENT ON TABLE jobs IS \'DROP\'; INSERT INTO permissions (key) VALUES (\'x\');',
    ["CREATE INDEX a ON jobs (id)", ("INSERT INTO permissions (key) VALUES (%s)", ['x'])],
])
def test_additions_keep_the_running_version_online(sql):
    assert risky_statement(sql) is None


@pytest.mark.parametrize('sql', [
    'DROP TABLE jobs', 'ALTER TABLE jobs DROP COLUMN title', 'ALTER TABLE jobs RENAME COLUMN title TO name',
    'ALTER TABLE jobs ADD COLUMN days integer, DROP COLUMN title', 'ALTER TABLE jobs ADD COLUMN days integer NOT NULL',
    "ALTER TABLE jobs ADD COLUMN days text NOT NULL CHECK (days <> 'DEFAULT')", 'ALTER TABLE jobs ALTER COLUMN title SET NOT NULL',
    'ALTER TABLE jobs ALTER COLUMN title TYPE integer', 'ALTER TABLE jobs ADD CONSTRAINT x CHECK (true)',
    'CREATE UNIQUE INDEX x ON jobs (title)', 'UPDATE jobs SET title = 1', 'DELETE FROM jobs', 'REVOKE SELECT ON jobs FROM a',
    'CREATE OR REPLACE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$', 'CREATE POLICY p ON jobs USING (true)',
    'DO $$ BEGIN DROP TABLE jobs; END $$', 'CREATE TABLE a (id int); ALTER TABLE jobs DROP COLUMN title',
])
def test_everything_else_needs_a_pause(sql):
    assert risky_statement(sql) is not None


def make(*operations, **values):
    return type('Migration', (migrations.Migration,), {'operations': list(operations), **values})('0099_x', 'database_schema')


def test_a_migration_can_say_so_itself():
    drop = migrations.RunSQL('DROP TABLE jobs')
    assert 'DROP TABLE' in reason_to_pause(make(drop))
    assert reason_to_pause(make(drop, keeps_old_version_working=True)) is None
    assert reason_to_pause(make(migrations.RunSQL('CREATE TABLE a (id int)'), keeps_old_version_working=False))
    assert 'RunPython' in reason_to_pause(make(migrations.RunPython(migrations.RunPython.noop)))


def test_changes_that_were_made_before_are_read_correctly():
    known = MigrationLoader(None).disk_migrations
    assert reason_to_pause(known['database_schema', '0027_ats_steps'])
    # It updates a setting, so somebody has to look at it.
    assert 'UPDATE' in reason_to_pause(known['database_schema', '0034_automatic_emails'])


@pytest.mark.django_db
def test_nothing_waiting_means_live():
    output = StringIO()
    call_command('release_mode', stdout=output)
    assert output.getvalue() == 'live\n'
