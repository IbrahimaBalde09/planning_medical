from __future__ import annotations

from typing import Dict, List, Tuple
import psycopg2

from .optimizer import Slot


def write_schedule_to_pg(
    dsn: str,
    schedule: Dict[Tuple[int, int], List[Slot]],
    year: int,
    month: int,
    wipe_month: bool = True,
):
    """
    Écrit les affectations dans la table public.affectation.

    wipe_month=True :
      - on supprime d'abord toutes les affectations du mois ciblé
      - puis on insère le nouveau planning

    wipe_month=False :
      - on conserve les affectations existantes
      - et on insère uniquement ce qui manque (ON CONFLICT DO NOTHING)
    """
    conn = psycopg2.connect(dsn)
    cur = conn.cursor()

    if wipe_month:
        cur.execute(
            """
            DELETE FROM affectation
            WHERE id_jour IN (
              SELECT id_jour FROM jour
              WHERE EXTRACT(YEAR FROM date)=%s AND EXTRACT(MONTH FROM date)=%s
            )
            """,
            (year, month),
        )

    insert_sql = """
      INSERT INTO affectation (
        id_jour,
        id_medecin,
        id_poste,
        heure_debut_effective,
        heure_fin_effective,
        statut
      )
      VALUES (%s, %s, %s, %s, %s, %s)
      ON CONFLICT (id_jour, id_poste, id_medecin) DO NOTHING
    """

    inserted = 0
    for (doctor_id, day_id), slots in schedule.items():
        for sl in slots:
            cur.execute(
                insert_sql,
                (day_id, doctor_id, sl.post_id, sl.start, sl.end, "PLANIFIE"),
            )
            inserted += 1

    conn.commit()
    cur.close()
    conn.close()

    return inserted