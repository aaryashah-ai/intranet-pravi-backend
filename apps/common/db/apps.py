from django.apps import AppConfig


class DatabaseSchemaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common.db"
    label = "database_schema"
    verbose_name = "Database schema migrations"
