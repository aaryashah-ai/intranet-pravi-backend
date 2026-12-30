from django.db.migrations.loader import MigrationLoader


def test_leave_and_recruitment_have_one_combined_migration_leaf():
    loader = MigrationLoader(None)
    app = 'database_schema'
    leaf = (app, '0022_shortlisted_and_hr_scheduling')
    assert loader.detect_conflicts() == {}
    assert loader.graph.leaf_nodes(app) == [leaf]
    plan = loader.graph.forwards_plan(leaf)
    assert (app, '0003_leave_constraints') in plan
    assert (app, '0006_interviews') in plan
    assert plan.index((app, '0003_leave_constraints')) < plan.index(leaf)
    assert plan.index((app, '0006_interviews')) < plan.index(leaf)
