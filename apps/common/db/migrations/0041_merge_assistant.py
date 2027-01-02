from django.db import migrations


class Migration(migrations.Migration):
    # The assistant and onboarding were written side by side, both after 0037. This only joins them, so a database that
    # already ran one of them still runs the other.
    keeps_old_version_working = True
    dependencies = [('database_schema', '0038_assistant'), ('database_schema', '0040_onboarding_form_templates')]
    operations = []
