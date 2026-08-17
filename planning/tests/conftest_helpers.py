"""Utilitaires partagés pour la suite de tests (création de données factices).

Les tables jour/poste/medecin/affectation sont managed=False (tables
existantes en production) : elles n'existent pas automatiquement dans une
base de test Django fraîchement créée. Ce module les crée par SQL brut au
début de la suite, comme le ferait la vraie base de production.
"""

from __future__ import annotations

from django.db import connection


def ensure_unmanaged_tables():
    with connection.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS jour (
                id_jour INTEGER PRIMARY KEY AUTOINCREMENT,
                date DATE NOT NULL UNIQUE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS poste (
                id_poste INTEGER PRIMARY KEY AUTOINCREMENT,
                nom VARCHAR(255) NOT NULL,
                heure_debut TIME,
                heure_fin TIME,
                min_personnel INTEGER
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS medecin (
                id_medecin INTEGER PRIMARY KEY AUTOINCREMENT,
                nom VARCHAR(255) NOT NULL,
                prenom VARCHAR(255) NOT NULL,
                specialite VARCHAR(255),
                anciennete INTEGER
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS affectation (
                id_affectation INTEGER PRIMARY KEY AUTOINCREMENT,
                id_jour INTEGER NOT NULL,
                id_poste INTEGER NOT NULL,
                id_medecin INTEGER NOT NULL,
                heure_debut_effective TIME,
                heure_fin_effective TIME,
                statut VARCHAR(30)
            )
        """)


def create_sample_doctors(n=20):
    from planning.models import Medecin

    specialites = [
        "Urgentiste", "Anesthésiste-réanimateur", "Chirurgien orthopédique",
        "Cardiologue", "Pédiatre", "Radiologue", "Neurologue", "Réanimateur",
        "Traumatologue",
    ]
    created = []
    for i in range(1, n + 1):
        medecin, _ = Medecin.objects.get_or_create(
            nom=f"Nom{i}", prenom=f"Prenom{i}",
            defaults={"specialite": specialites[i % len(specialites)], "anciennete": (i % 15) + 1},
        )
        created.append(medecin)
    return created


def create_sample_postes():
    from datetime import time

    from planning.models import Poste

    postes = [
        ("Urgences Jour", time(8, 0), time(20, 0), 2),
        ("Urgences Nuit", time(20, 0), time(8, 0), 1),
    ]
    created = []
    for nom, debut, fin, minp in postes:
        poste, _ = Poste.objects.get_or_create(
            nom=nom, defaults={"heure_debut": debut, "heure_fin": fin, "min_personnel": minp}
        )
        created.append(poste)
    return created
