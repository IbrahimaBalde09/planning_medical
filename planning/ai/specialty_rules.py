from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import List, Optional


@dataclass(frozen=True)
class RequiredSpecialtyRule:
    """
    Une règle de spécialité obligatoire sur une plage horaire.
    - start/end en heures locales (Europe/Paris).
    - Si end < start, la plage traverse minuit.
    """
    start: time
    end: time
    specialties_any_of: List[str]  # au moins 1 médecin dans cette liste doit couvrir ce créneau


def default_rules() -> List[RequiredSpecialtyRule]:
    """
    Règles "urgences réalistes" par défaut (modifiable).
    Idée:
    - 24/7 : au moins 1 Réanimateur
    - Nuit (20:00-08:00) : au moins 1 Anesthésiste-réanimateur
    - Journée (08:00-20:00) : au moins 1 Traumatologue (souvent indispensable aux urgences)
    """
    return [
        RequiredSpecialtyRule(time(0, 0), time(23, 59), ["Réanimateur"]),
        RequiredSpecialtyRule(time(20, 0), time(8, 0), ["Anesthésiste-réanimateur"]),
        RequiredSpecialtyRule(time(8, 0), time(20, 0), ["Traumatologue", "Chirurgien orthopédique"]),
    ]


def rule_applies(rule: RequiredSpecialtyRule, t: time) -> bool:
    """Retourne True si l'heure t tombe dans la plage start->end (avec gestion minuit)."""
    if rule.end > rule.start:
        return rule.start <= t < rule.end
    # traverse minuit
    return t >= rule.start or t < rule.end


def required_specialties_at(t: time, rules: Optional[List[RequiredSpecialtyRule]] = None) -> List[List[str]]:
    """
    Pour une heure t, retourne une liste de contraintes "au moins un de".
    Exemple: [[Réanimateur], [Anesthésiste-réanimateur]]
    """
    rules = rules or default_rules()
    needed: List[List[str]] = []
    for r in rules:
        if rule_applies(r, t):
            needed.append(r.specialties_any_of)
    return needed