"""Tests de sécurité de la configuration (scheduler/settings.py).

Vérifient que les valeurs sensibles ne sont plus codées en dur (régression
possible : SECRET_KEY et mot de passe PostgreSQL étaient auparavant écrits
directement dans settings.py, versionné avec le code).
"""

from __future__ import annotations

from django.conf import settings
from django.test import TestCase


class SettingsSecurityTests(TestCase):
    def test_secret_key_is_not_the_old_hardcoded_value(self):
        self.assertNotEqual(settings.SECRET_KEY, "django-insecure-change-me")

    def test_database_password_is_not_hardcoded_default(self):
        db_config = settings.DATABASES["default"]
        if db_config["ENGINE"].endswith("postgresql"):
            self.assertNotEqual(db_config.get("PASSWORD"), "Password123")

    def test_allowed_hosts_is_configured(self):
        self.assertIsInstance(settings.ALLOWED_HOSTS, list)
