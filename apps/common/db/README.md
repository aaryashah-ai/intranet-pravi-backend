# Database access conventions

PostgreSQL is the source of truth. `schema/*.sql` contains the DDL, and the `database_schema`
Django migration executes each SQL statement in a transaction. Do not define business tables with
Django models or issue ad hoc DDL in app code. Database changes get a new numbered SQL file and a
matching Django migration; never edit an already-applied migration.

Use parameterized SQL through `queries.py` (or a domain `queries/` module). Never interpolate
values into SQL strings. Put multi-statement business operations in a domain `services/` function
and wrap them in `django.db.transaction.atomic()` so the state change, history row, and outbox row
commit together. Keep access-limiting conditions in the same SQL query that reads the record.

Do not let frontend code connect to PostgreSQL. In production, run migrations using a migration
account with DDL privileges, then run Django using a separate least-privilege account that can
read/write application tables but cannot alter the schema. Keep backups and restore checks as part
of deployment operations.
