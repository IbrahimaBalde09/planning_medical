from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Set

import psycopg2


# ---------------------------
# DATA STRUCTURES
# ---------------------------
@dataclass(frozen=True)
class Doctor:
    id: int
    nom: str
    prenom: str
    competences: Set[int]


@dataclass(frozen=True)
class Day:
    id: int
    d: date
    type_jour: str


@dataclass(frozen=True)
class Post:
    id: int
    nom: str
    type_poste: str
    start: time
    end: time
    min_personnel: int
    max_personnel: int
    competences_requises: Set[int]
    is_night: bool


@dataclass(frozen=True)
class Rules:
    rest_hours_min: int = 11
    max_hours_week: int = 48
    max_consecutive_nights: int = 3


@dataclass(frozen=True)
class ConstraintMed:
    doctor_id: int
    type_contrainte: str
    debut: datetime | None
    fin: datetime | None
    valeur: str | None


# ---------------------------
# HELPERS
# ---------------------------
def is_night_post(start: time, end: time) -> bool:
    # traverse minuit ou commence tard
    return (end <= start) or (start.hour >= 18)


def _safe_int_from_text(x: str | None) -> int | None:
    if x is None:
        return None
    s = str(x).strip().replace(",", ".")
    try:
        return int(float(s))
    except Exception:
        return None


def load_rules(cur) -> Rules:
    """
    Table regle_generale:
      id_regle, nom, categorie, description, valeur (valeur est TEXT)

    On détecte:
      - repos min en heures
      - max heures semaine
      - max nuits consécutives
    via mots clés dans nom/categorie/description.
    """
    rest = 11
    max_week = 48
    max_nights = 3

    cur.execute("SELECT nom, categorie, description, valeur FROM regle_generale")
    for nom, cat, desc, val in cur.fetchall():
        key = f"{nom or ''} {cat or ''} {desc or ''}".lower()
        iv = _safe_int_from_text(val)

        if iv is None:
            continue

        if "repos" in key and ("heure" in key or "h" in key):
            rest = iv
        elif ("semaine" in key or "hebdo" in key) and ("heure" in key or "h" in key):
            max_week = iv
        elif "nuit" in key and ("consecut" in key or "conséc" in key or "consecutive" in key):
            max_nights = iv

    return Rules(rest_hours_min=rest, max_hours_week=max_week, max_consecutive_nights=max_nights)


# ---------------------------
# ✅ NEW: AUTO-CREATE DAYS
# ---------------------------
def ensure_month_days(dsn: str, year: int, month: int):
    """
    Crée automatiquement les lignes de la table 'jour' pour le mois demandé
    si elles n'existent pas encore.
    Utilise ON CONFLICT(date) DO NOTHING car date est UNIQUE (jour_date_key).
    """
    conn = psycopg2.connect(dsn)
    cur = conn.cursor()

    # Premier jour du mois
    d = date(year, month, 1)

    # Dernier jour du mois
    if month == 12:
        last = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)

    while d <= last:
        cur.execute(
            """
            INSERT INTO jour (date, type_jour)
            VALUES (
                %s,
                CASE
                    WHEN EXTRACT(DOW FROM %s::date) IN (0,6) THEN 'Week-end'
                    ELSE 'Ouvré'
                END
            )
            ON CONFLICT (date) DO NOTHING
            """,
            (d, d),
        )
        d += timedelta(days=1)

    conn.commit()
    cur.close()
    conn.close()


# ---------------------------
# MAIN LOADER
# ---------------------------
def load_month_data(dsn: str, year: int, month: int):
    """
    Charge les données du mois depuis PostgreSQL selon TON schéma.
    - jours: table jour (id_jour, date, type_jour)
    - médecins: table medecin
    - postes: table poste
    - compétences: medecin_competence, poste_competence
    - règles: regle_generale
    - contraintes: contrainte_medecin
    """
    conn = psycopg2.connect(dsn)
    cur = conn.cursor()

    # ---- Days
    cur.execute(
        """
        SELECT id_jour, date, COALESCE(type_jour,'')
        FROM jour
        WHERE EXTRACT(YEAR FROM date)=%s AND EXTRACT(MONTH FROM date)=%s
        ORDER BY date
        """,
        (year, month),
    )
    days = [Day(id=r[0], d=r[1], type_jour=r[2]) for r in cur.fetchall()]

    # ---- Doctors
    cur.execute("SELECT id_medecin, nom, prenom FROM medecin ORDER BY id_medecin")
    raw_docs = cur.fetchall()

    # ---- Doctor competencies
    cur.execute("SELECT id_medecin, id_competence FROM medecin_competence")
    comp_map: Dict[int, Set[int]] = {}
    for mid, cid in cur.fetchall():
        comp_map.setdefault(mid, set()).add(cid)

    doctors = [
        Doctor(id=mid, nom=nom, prenom=prenom, competences=comp_map.get(mid, set()))
        for (mid, nom, prenom) in raw_docs
    ]

    # ---- Post competencies
    cur.execute("SELECT id_poste, id_competence FROM poste_competence")
    post_comp: Dict[int, Set[int]] = {}
    for pid, cid in cur.fetchall():
        post_comp.setdefault(pid, set()).add(cid)

    # ---- Posts
    # Si tu as ajouté id_poste_parent (recommandé), on prend uniquement les sous-postes (id_poste_parent IS NOT NULL)
    # Sinon, on prend tous les postes.
    cur.execute(
        """
        SELECT EXISTS (
          SELECT 1
          FROM information_schema.columns
          WHERE table_schema='public' AND table_name='poste' AND column_name='id_poste_parent'
        )
        """
    )
    has_parent_col = cur.fetchone()[0]

    if has_parent_col:
        cur.execute(
            """
            SELECT id_poste, COALESCE(nom,''), COALESCE(type_poste,''), heure_debut, heure_fin,
                   COALESCE(min_personnel,0), COALESCE(max_personnel,0)
            FROM poste
            WHERE id_poste_parent IS NOT NULL
            ORDER BY id_poste
            """
        )
    else:
        cur.execute(
            """
            SELECT id_poste, COALESCE(nom,''), COALESCE(type_poste,''), heure_debut, heure_fin,
                   COALESCE(min_personnel,0), COALESCE(max_personnel,0)
            FROM poste
            ORDER BY id_poste
            """
        )

    posts: List[Post] = []
    for pid, nom, type_poste, hd, hf, minp, maxp in cur.fetchall():
        posts.append(
            Post(
                id=pid,
                nom=nom,
                type_poste=type_poste,
                start=hd,
                end=hf,
                min_personnel=int(minp),
                max_personnel=int(maxp),
                competences_requises=post_comp.get(pid, set()),
                is_night=is_night_post(hd, hf),
            )
        )

    # ---- Rules
    rules = load_rules(cur)

    # ---- Constraints
    cur.execute(
        """
        SELECT id_medecin, COALESCE(type_contrainte,''), debut, fin, valeur
        FROM contrainte_medecin
        """
    )
    constraints = [
        ConstraintMed(
            doctor_id=r[0],
            type_contrainte=r[1],
            debut=r[2],
            fin=r[3],
            valeur=r[4],
        )
        for r in cur.fetchall()
    ]

    cur.close()
    conn.close()

    return doctors, days, posts, rules, constraints