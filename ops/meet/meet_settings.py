"""Settings for the local-only Attendee API and two isolated participants."""
import os
from attendee.settings.development import *  # noqa: F403

DEBUG = False
SITE_DOMAIN = "127.0.0.1:18765"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
DATABASES["default"]["PASSWORD"] = os.environ["POSTGRES_PASSWORD"]
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
for alias in ("default", "bot_debug_screenshots", "audio_chunks", "recordings"):
    STORAGES[alias] = {"BACKEND": "django.core.files.storage.InMemoryStorage"}
LOGGING["root"]["level"] = "WARNING"
LOGGING["loggers"]["django"]["level"] = "WARNING"
LOGGING["loggers"]["bots.bot_controller.bot_websocket_client"] = {
    "handlers": [], "level": "CRITICAL", "propagate": False,
}
