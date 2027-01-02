from django.urls import path

from . import views

urlpatterns = [
    path("csrf/", views.csrf_token, name="csrf-token"),
    path("google/login/", views.google_login, name="google-login"),
    path("google/callback/", views.google_callback, name="google-callback"),
    path("microsoft/login/", views.microsoft_login, name="microsoft-login"),
    path("microsoft/callback/", views.microsoft_callback, name="microsoft-callback"),
    path("staging/login/", views.staging_login, name="staging-login"),
    path("logout/", views.logout, name="logout"),
]
