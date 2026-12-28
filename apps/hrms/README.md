# HRMS domain

This domain is planned for version 2. Keep parameterized SQL in `queries/` and leave, team, and
employee workflows in `services/` when that work starts. Put schema changes in the shared numbered
SQL migration chain; reuse shared infrastructure only where the behavior is truly common.
