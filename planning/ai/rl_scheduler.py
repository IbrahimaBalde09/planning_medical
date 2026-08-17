"""Moteur de planning par apprentissage par renforcement (TD-learning).

Ce fichier était vide depuis le début du projet — un stub jamais implémenté
alors que le module était déjà annoncé dans l'architecture. Il constitue
désormais un vrai 3e moteur de génération, complémentaire de :

- planning.ai.constraint_optimizer (glouton, rapide, par défaut)
- planning.ai.cpsat_optimizer (solveur combinatoire, équité optimale prouvée)

Approche retenue : apprentissage par différence temporelle (TD(0)), pas de
deep RL (pas de PyTorch/Gym : dépendances lourdes et fragiles, hors de
propos pour un espace d'états aussi compact). L'agent apprend une fonction
de valeur V(état) sur l'historique réel des affectations, rejouées comme
une trajectoire chronologique par médecin :

    V(s) ← V(s) + α · [ r + γ · V(s') − V(s) ]

où :
- s = état du médecin juste avant une affectation (charge hebdo, nombre de
  nuits/week-ends déjà faits ce mois, fatigue cumulée, compatibilité)
- r = récompense réelle observée : +1 si l'affectation est restée stable,
  -1 si elle a fini par être marquée A_REPLANIFIER/REMPLACEMENT (même
  signal que planning.ai.history_predictor, mais exploité ici comme un
  signal de renforcement séquentiel plutôt qu'une classification isolée)
- s' = état résultant après l'affectation

La fonction de valeur apprise sert ensuite de bonus/malus dans le score du
moteur glouton (voir RLConstraintOptimizer plus bas) : un état
historiquement associé à des affectations stables est favorisé, sans
remplacer aucune des contraintes dures existantes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Tuple

try:
    from planning.ai.constraint_optimizer import ConstraintOptimizer, DoctorState, ShiftPattern
    from planning.ai.fatigue_simulator import FatigueSimulator
    from planning.ai.skill_matrix import compatibility_score_for_doctor
    from planning.models import Affectation, Medecin
except Exception:  # pragma: no cover
    from scheduler.models import Affectation, Medecin

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)
VALUE_TABLE_PATH = MODEL_DIR / "rl_value_table.json"

HOURS_BUCKETS = 5      # 0-4 : proportion de la charge hebdo max déjà atteinte
COUNT_BUCKETS = 4       # 0-3 : nombre de nuits/week-ends déjà faits ce mois (plafonné)
FATIGUE_BUCKETS = 4     # 0-3 : niveau de fatigue (0.0-1.0 découpé en 4)
COMPAT_BUCKETS = 3      # 0-2 : compatibilité faible/moyenne/forte
SENIORITY_BUCKETS = 3   # 0-2 : junior/confirmé/senior

DEFAULT_ALPHA = 0.3
DEFAULT_GAMMA = 0.85
DISRUPTED_STATUSES = {"A_REPLANIFIER", "REMPLACEMENT"}

State = Tuple[int, int, int, int, int, int]


def _bucket(value: float, n_buckets: int, max_value: float) -> int:
    if max_value <= 0:
        return 0
    ratio = max(0.0, min(1.0, value / max_value))
    idx = int(ratio * n_buckets)
    return min(n_buckets - 1, idx)


def discretize_state(
    *,
    weekly_hours: float,
    max_weekly_hours: float,
    night_count_month: int,
    weekend_count_month: int,
    fatigue_level: float,
    compatibility: float,
    seniority_years: float = 0.0,
) -> State:
    """Discrétise un état continu en un tuple hashable (clé de la table de valeurs).

    L'ancienneté est incluse comme dimension à part entière : sans elle, le
    modèle ne peut apprendre que des patterns liés à la charge de travail
    COURANTE (heures, nuits déjà faites...), pas des patterns liés à
    l'identité/l'expérience du médecin lui-même — une régression constatée
    en test (un médecin junior et un médecin senior au même niveau de
    charge instantanée recevaient alors des valeurs apprises identiques,
    alors que le risque réel diffère selon leur expérience).
    """
    return (
        _bucket(weekly_hours, HOURS_BUCKETS, max_weekly_hours),
        _bucket(night_count_month, COUNT_BUCKETS, 12),
        _bucket(weekend_count_month, COUNT_BUCKETS, 10),
        _bucket(fatigue_level, FATIGUE_BUCKETS, 1.0),
        _bucket(compatibility, COMPAT_BUCKETS, 1.0),
        _bucket(seniority_years, SENIORITY_BUCKETS, 15.0),
    )


@dataclass
class RLTrainingResult:
    episodes_replayed: int
    states_learned: int
    mode: str
    mean_value: float


class RLValueFunction:
    """Table de valeurs V(état) apprise par TD-learning, persistée en JSON
    (un simple dict état->valeur, pas besoin de joblib/pickle pour une
    table de cette taille — plus lisible et sans dépendance binaire)."""

    def __init__(self):
        self.table: Dict[State, float] = {}
        self.visit_counts: Dict[State, int] = {}

    def value(self, state: State) -> float:
        return self.table.get(state, 0.0)

    def update(self, state: State, reward: float, next_state: State | None, alpha: float, gamma: float) -> None:
        current = self.table.get(state, 0.0)
        future = self.table.get(next_state, 0.0) if next_state is not None else 0.0
        td_target = reward + gamma * future
        self.table[state] = current + alpha * (td_target - current)
        self.visit_counts[state] = self.visit_counts.get(state, 0) + 1

    def save(self, path: Path = VALUE_TABLE_PATH) -> None:
        serializable = {
            "table": {"|".join(map(str, k)): v for k, v in self.table.items()},
            "visit_counts": {"|".join(map(str, k)): v for k, v in self.visit_counts.items()},
        }
        path.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = VALUE_TABLE_PATH) -> "RLValueFunction":
        instance = cls()
        if not path.exists():
            return instance
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            instance.table = {
                tuple(int(x) for x in k.split("|")): v
                for k, v in data.get("table", {}).items()
            }
            instance.visit_counts = {
                tuple(int(x) for x in k.split("|")): v
                for k, v in data.get("visit_counts", {}).items()
            }
        except Exception:
            pass
        return instance


_VALUE_FUNCTION_CACHE: RLValueFunction | None = None


def _hours_between(start_hour, end_hour) -> int:
    if start_hour is None or end_hour is None:
        return 4
    delta = (end_hour.hour - start_hour.hour) % 24
    return delta or 24


def _replay_doctor_trajectory(
    medecin: Medecin,
    affectations: List[Affectation],
    disrupted_ids: set,
    value_fn: RLValueFunction,
    alpha: float,
    gamma: float,
) -> int:
    """Rejoue chronologiquement les affectations d'UN médecin et met à
    jour la table de valeurs par TD(0). Retourne le nombre de transitions
    apprises."""
    ordered = sorted(
        (a for a in affectations if a.id_jour and a.id_jour.date),
        key=lambda a: a.id_jour.date,
    )
    if not ordered:
        return 0

    fatigue = FatigueSimulator()
    night_count = 0
    weekend_count = 0
    weekly_hours: Dict[Any, float] = {}
    max_weekly_hours = 48.0
    transitions = 0

    prev_state: State | None = None

    for aff in ordered:
        d = aff.id_jour.date
        week_key = d.isocalendar()[:2]
        hours = _hours_between(aff.heure_debut_effective, aff.heure_fin_effective)
        start = aff.heure_debut_effective
        poste_nom = (aff.id_poste.nom or "").lower() if aff.id_poste else ""
        is_night = bool(start and (start.hour >= 20 or start.hour < 8)) or "nuit" in poste_nom
        is_weekend = d.weekday() >= 5

        fatigue_level = fatigue.compute_fatigue(medecin.id_medecin, d)
        specialite = (getattr(medecin, "specialite", None) or "").strip().lower()
        try:
            compatibility = compatibility_score_for_doctor(specialite, poste_nom)
        except Exception:
            compatibility = 0.5

        state_before = discretize_state(
            weekly_hours=weekly_hours.get(week_key, 0.0),
            max_weekly_hours=max_weekly_hours,
            night_count_month=night_count,
            weekend_count_month=weekend_count,
            fatigue_level=fatigue_level,
            compatibility=compatibility,
            seniority_years=float(getattr(medecin, "anciennete", None) or 0),
        )

        reward = -1.0 if aff.id_affectation in disrupted_ids else 1.0

        if prev_state is not None:
            value_fn.update(prev_state, reward, state_before, alpha, gamma)
            transitions += 1

        # Mise à jour de l'état pour la transition suivante.
        weekly_hours[week_key] = weekly_hours.get(week_key, 0.0) + hours
        if is_night:
            night_count += 1
        if is_weekend:
            weekend_count += 1
        fatigue.update(medecin.id_medecin, d, hours, is_night)

        prev_state = state_before

    # Dernière transition : pas d'état suivant observé (fin de trajectoire).
    if prev_state is not None:
        value_fn.update(prev_state, 1.0 if ordered[-1].id_affectation not in disrupted_ids else -1.0, None, alpha, gamma)
        transitions += 1

    return transitions


def train(alpha: float = DEFAULT_ALPHA, gamma: float = DEFAULT_GAMMA) -> RLTrainingResult:
    """Entraîne (ou complète) la table de valeurs à partir de tout
    l'historique réel disponible, puis la persiste."""
    from planning.ai.history_predictor import _disrupted_affectation_ids

    value_fn = RLValueFunction.load()

    medecins = list(Medecin.objects.all())
    if not medecins:
        return RLTrainingResult(0, 0, "no_data", 0.0)

    disrupted_ids = _disrupted_affectation_ids()
    all_affectations = list(
        Affectation.objects.select_related("id_jour", "id_poste").only(
            "id_medecin_id", "id_jour", "id_poste", "heure_debut_effective", "heure_fin_effective", "statut"
        )
    )

    if not all_affectations:
        return RLTrainingResult(0, 0, "no_data", 0.0)

    by_doctor: Dict[int, List[Affectation]] = {}
    for aff in all_affectations:
        by_doctor.setdefault(aff.id_medecin_id, []).append(aff)

    total_transitions = 0
    for medecin in medecins:
        affs = by_doctor.get(medecin.id_medecin, [])
        total_transitions += _replay_doctor_trajectory(medecin, affs, disrupted_ids, value_fn, alpha, gamma)

    value_fn.save()

    global _VALUE_FUNCTION_CACHE
    _VALUE_FUNCTION_CACHE = value_fn

    mean_value = round(sum(value_fn.table.values()) / len(value_fn.table), 4) if value_fn.table else 0.0
    mode = "real_history" if total_transitions >= 20 else "insufficient_history"

    return RLTrainingResult(
        episodes_replayed=total_transitions,
        states_learned=len(value_fn.table),
        mode=mode,
        mean_value=mean_value,
    )


def get_value_function() -> RLValueFunction:
    global _VALUE_FUNCTION_CACHE
    if _VALUE_FUNCTION_CACHE is None:
        _VALUE_FUNCTION_CACHE = RLValueFunction.load()
    return _VALUE_FUNCTION_CACHE


class RLConstraintOptimizer(ConstraintOptimizer):
    """Variante du moteur glouton où le score de chaque candidat est ajusté
    par la valeur apprise par renforcement de l'état résultant.

    Réutilise intégralement les contraintes dures et la logique de
    planning.ai.constraint_optimizer.ConstraintOptimizer (repos, charge
    hebdomadaire, compatibilité, fatigue déjà en place) — seul le score de
    préférence entre candidats valides est enrichi, jamais les contraintes
    elles-mêmes.
    """

    RL_SCORE_WEIGHT = 1500.0  # amplitude du bonus/malus RL dans le score (mêmes ordres de grandeur que les autres pénalités)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.value_fn = get_value_function()

    def _pattern_score(self, d: date, med_id: int, pattern: ShiftPattern, states: Dict[int, DoctorState]) -> float:
        base_score = super()._pattern_score(d, med_id, pattern, states)

        state = states[med_id]
        week = self._week_key(d)
        fatigue_level = self.fatigue.compute_fatigue(med_id, d)

        # Le poste précis n'est résolu que plus tard dans le pipeline (voir
        # _find_poste_for_block) : à ce stade, on ne dispose que d'un
        # indicateur binaire de compatibilité spécialité/pattern, déjà
        # calculé et testé par la classe parente plutôt qu'un score continu
        # nécessitant le nom exact du poste.
        compatibility = 1.0 if self._pattern_specialty_ok(med_id, pattern) else 0.3

        rl_state = discretize_state(
            weekly_hours=state.weekly_hours.get(week, 0.0),
            max_weekly_hours=40.0,
            night_count_month=state.night_shifts,
            weekend_count_month=state.weekend_shifts,
            fatigue_level=fatigue_level,
            compatibility=compatibility,
            seniority_years=float(getattr(self._get_medecin(med_id), "anciennete", None) or 0),
        )

        learned_value = self.value_fn.value(rl_state)  # entre environ -1 et 1
        # Un état à forte valeur apprise (historiquement stable) réduit le
        # score (= plus favorable) ; un état associé à des perturbations
        # passées l'augmente.
        base_score -= learned_value * self.RL_SCORE_WEIGHT

        return base_score
