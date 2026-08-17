from __future__ import annotations

from typing import Dict, Iterable, List, Set, Tuple


SPECIALTY_GROUPS: Dict[str, Tuple[str, ...]] = {
    "anesthesie": (
        "anesth",
        "anesthésiste",
        "anesthesiste",
        "réanimateur",
        "reanimateur",
        "réanimation",
        "reanimation",
    ),
    "chirurgie": (
        "chir",
        "chirurgien",
        "chirurgie",
        "viscéral",
        "visceral",
        "orthop",
        "orthopédique",
        "orthopedique",
    ),
    "urgence": (
        "urgence",
        "urgentiste",
        "médecine d'urgence",
        "medecine d'urgence",
    ),
    "cardiologie": (
        "cardio",
        "cardiologue",
        "cardiologie",
    ),
    "pediatrie": (
        "pediatr",
        "pédiatr",
        "pediatre",
        "pédiatre",
        "pédiatrie",
        "pediatrie",
    ),
    "radiologie": (
        "radio",
        "radiologue",
        "radiologie",
    ),
    "neurologie": (
        "neuro",
        "neurologue",
        "neurologie",
    ),
    "pneumologie": (
        "pneumo",
        "pneumologue",
        "pneumologie",
    ),
    "endocrinologie": (
        "endocrino",
        "endocrinologue",
        "endocrinologie",
    ),
    "urologie": (
        "urologue",
        "urologie",
    ),
    "ophtalmologie": (
        "ophtalmo",
        "ophtalmologiste",
        "ophtalmologue",
        "ophtalmologie",
        "orl",
    ),
    "traumatologie": (
        "traumato",
        "traumatologue",
        "traumatologie",
    ),
    "nephrologie": (
        "néphro",
        "nephro",
        "néphrologue",
        "nephrologue",
        "néphrologie",
        "nephrologie",
    ),
    "infectiologie": (
        "infectio",
        "infectiologue",
        "infectiologie",
    ),
    "psychiatrie": (
        "psy",
        "psychiatre",
        "psychiatrie",
    ),
    "generaliste": (
        "general",
        "général",
        "generaliste",
        "généraliste",
        "médecine générale",
        "medecine generale",
    ),
}


POSTE_TEAM_RULES: Dict[str, Tuple[str, ...]] = {
    "bloc opératoire": ("chirurgie", "anesthesie"),
    "bloc operatoire": ("chirurgie", "anesthesie"),
    "bloc": ("chirurgie", "anesthesie"),
    "chir": ("chirurgie", "anesthesie"),
    "opération": ("chirurgie", "anesthesie"),
    "operation": ("chirurgie", "anesthesie"),

    "garde nuit": ("urgence", "anesthesie", "generaliste"),
    "nuit": ("urgence", "anesthesie", "generaliste"),
    "00-04": ("urgence", "anesthesie", "generaliste"),
    "04-08": ("urgence", "anesthesie", "generaliste"),

    "soins intensifs": ("anesthesie", "urgence"),
    "intensifs": ("anesthesie", "urgence"),
    "réa": ("urgence", "anesthesie"),
    "rea": ("urgence", "anesthesie"),
    "réanimation": ("urgence", "anesthesie"),
    "reanimation": ("urgence", "anesthesie"),

    "urgence": ("urgence", "anesthesie", "traumatologie"),
    "urgences": ("urgence", "anesthesie", "traumatologie"),

    "cardio": ("cardiologie", "urgence"),
    "pédiatr": ("pediatrie", "urgence"),
    "pediatr": ("pediatrie", "urgence"),
    "radio": ("radiologie", "urgence"),
    "neuro": ("neurologie", "urgence"),
    "pneumo": ("pneumologie", "urgence"),
    "endocrino": ("endocrinologie", "generaliste"),
    "urologie": ("urologie", "generaliste"),
    "ophtalmo": ("ophtalmologie", "generaliste"),
    "traumato": ("traumatologie", "urgence"),
    "néphro": ("nephrologie", "generaliste"),
    "nephro": ("nephrologie", "generaliste"),
    "psy": ("psychiatrie", "generaliste"),
    "infectio": ("infectiologie", "urgence"),
}


RELATED_GROUPS: Dict[str, Tuple[str, ...]] = {
    "urgence": ("anesthesie", "traumatologie", "generaliste", "infectiologie"),
    "anesthesie": ("urgence", "generaliste"),
    "chirurgie": ("traumatologie",),
    "pediatrie": ("generaliste", "urgence"),
    "cardiologie": ("urgence", "generaliste"),
    "traumatologie": ("urgence", "chirurgie"),
    "infectiologie": ("urgence", "generaliste"),
    "generaliste": ("urgence",),
}


def normalize(value: str) -> str:
    return (value or "").strip().lower()


def doctor_groups(specialite: str) -> Set[str]:
    text = normalize(specialite)
    groups: Set[str] = set()

    for group, tokens in SPECIALTY_GROUPS.items():
        if any(token in text for token in tokens):
            groups.add(group)

    if not groups:
        groups.add("generaliste")

    return groups


def required_groups_for_poste(poste_name: str) -> Tuple[str, ...]:
    text = normalize(poste_name)

    for keyword, groups in POSTE_TEAM_RULES.items():
        if keyword in text:
            return groups

    return ("generaliste", "urgence")


def compatibility_score_for_doctor(specialite: str, poste_name: str) -> float:
    doctor = doctor_groups(specialite)
    required = set(required_groups_for_poste(poste_name))

    if not required:
        return 0.60

    direct_matches = doctor.intersection(required)

    if direct_matches:
        return 1.0

    related_score = 0.0

    for group in doctor:
      related = set(RELATED_GROUPS.get(group, tuple()))
      if related.intersection(required):
          related_score = max(related_score, 0.55)

    if "generaliste" in doctor:
        related_score = max(related_score, 0.45)

    return related_score


def is_doctor_compatible_with_poste(specialite: str, poste_name: str) -> bool:
    return compatibility_score_for_doctor(specialite, poste_name) >= 0.85


def team_complementarity_score(
    poste_names: Iterable[str],
    doctor_specialities: Iterable[str],
) -> float:
    required: Set[str] = set()

    for poste_name in poste_names:
        required.update(required_groups_for_poste(poste_name))

    covered: Set[str] = set()

    for specialite in doctor_specialities:
        covered.update(doctor_groups(specialite))

    if not required:
        return 0.60

    direct = len(required.intersection(covered)) / len(required)
    related_bonus = 0.0

    for group in covered:
        related = set(RELATED_GROUPS.get(group, tuple()))
        if related.intersection(required):
            related_bonus += 0.10

    return min(1.0, direct + related_bonus)


def missing_team_groups(
    poste_names: Iterable[str],
    doctor_specialities: Iterable[str],
) -> List[str]:
    required: Set[str] = set()

    for poste_name in poste_names:
        required.update(required_groups_for_poste(poste_name))

    covered: Set[str] = set()

    for specialite in doctor_specialities:
        covered.update(doctor_groups(specialite))

    return sorted(required - covered)