from django.conf import settings

from apps.assistant.providers import fake, openai_compatible


def provider():
    return fake if settings.DEBUG and settings.AI_API_KEY == 'fake' else openai_compatible
