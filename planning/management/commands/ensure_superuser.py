"""Crée (ou met à jour le mot de passe d') un compte administrateur, de
façon idempotente — utilisable en toute sécurité dans une étape de build
de déploiement (contrairement à `createsuperuser`, qui échoue si le compte
existe déjà).

Lit les identifiants depuis les variables d'environnement :
    DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL, DJANGO_SUPERUSER_PASSWORD

Exemple :
    python manage.py ensure_superuser
"""

from __future__ import annotations

import os

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Crée ou met à jour un compte administrateur à partir des variables d'environnement."

    def handle(self, *args, **options):
        username = os.getenv("DJANGO_SUPERUSER_USERNAME")
        email = os.getenv("DJANGO_SUPERUSER_EMAIL", "")
        password = os.getenv("DJANGO_SUPERUSER_PASSWORD")

        if not username or not password:
            self.stdout.write(
                "DJANGO_SUPERUSER_USERNAME / DJANGO_SUPERUSER_PASSWORD non définis "
                "— aucun compte administrateur créé (normal si déjà fait manuellement)."
            )
            return

        user, created = User.objects.get_or_create(
            username=username,
            defaults={"email": email, "is_staff": True, "is_superuser": True},
        )
        user.email = email or user.email
        user.is_staff = True
        user.is_superuser = True
        user.set_password(password)
        user.save()

        if created:
            self.stdout.write(self.style.SUCCESS(f"✅ Compte administrateur créé : {username}"))
        else:
            self.stdout.write(self.style.SUCCESS(f"✅ Mot de passe administrateur mis à jour : {username}"))
