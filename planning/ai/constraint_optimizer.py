from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Optional, Set, Tuple

from django.db import transaction

from planning.ai.fatigue_simulator import FatigueSimulator

try:
    from planning.models import Affectation, Indisponibilite, Jour, Medecin, MedecinPreference, Poste
except Exception:
    from scheduler.models import Affectation, Indisponibilite, Jour, Medecin, MedecinPreference, Poste


# 24h couvertes par 6 blocs de 4h.
# Une garde médecin = 8h = 2 blocs consécutifs.
BLOCKS_4H: List[Tuple[str, time, time]] = [
    ("00-04", time(0, 0), time(4, 0)),
    ("04-08", time(4, 0), time(8, 0)),
    ("08-12", time(8, 0), time(12, 0)),
    ("12-16", time(12, 0), time(16, 0)),
    ("16-20", time(16, 0), time(20, 0)),
    ("20-24", time(20, 0), time(0, 0)),
]

NIGHT_BLOCK_CODES: Set[str] = {"20-24", "00-04", "04-08"}

AUTO_STATUS = "AUTO_160H_20MEDECINS"

AUTO_STATUSES = {
    "AUTO",
    "AUTO_V3",
    "AUTO_SPECIALITES",
    "AUTO_CONSTRAINTS_2H",
    "AUTO_CONTRAINTES_STRICTES",
    "AUTO_EQUITE_8H_4H",
    "AUTO_160H_20MEDECINS",
}

SPECIALTY_RULES: Dict[str, Tuple[str, ...]] = {
    "cardio": ("cardio", "cardiologue", "cardiologie"),
    "pediatr": ("pediatr", "pédiatr", "pediatre", "pédiatre"),
    "chir": ("chir", "chirurgien", "chirurgie"),
    "neuro": ("neuro", "neurologue", "neurologie"),
    "radio": ("radio", "radiologue", "radiologie"),
    "anesth": ("anesth", "anesthésiste", "anesthesiste", "réanimateur", "reanimateur"),
    "urgence": ("urgence", "urgentiste", "réanimateur", "reanimateur"),
    "psy": ("psy", "psychiatre", "psychiatrie"),
    "derm": ("derm", "dermatologue", "dermatologie"),
    "opht": ("opht", "ophtalmo", "ophtalmologue"),
    "orl": ("orl",),
    "gastro": ("gastro", "gastroentérologue", "gastroenterologue"),
    "pneumo": ("pneumo", "pneumologue", "pneumologie"),
    "nephro": ("néphro", "nephro", "néphrologue", "nephrologue"),
    "uro": ("uro", "urologue", "urologie"),
    "infectio": ("infectio", "infectiologue"),
}


@dataclass(frozen=True)
class Block:
    code: str
    start: time
    end: time

    def start_dt(self, d: date) -> datetime:
        return datetime.combine(d, self.start)

    def end_dt(self, d: date) -> datetime:
        start = self.start_dt(d)
        end = datetime.combine(d, self.end)
        if end <= start:
            end += timedelta(days=1)
        return end


@dataclass(frozen=True)
class ShiftPattern:
    codes: Tuple[str, ...]
    start_index: int

    @property
    def label(self) -> str:
        return f"{self.codes[0]} → {self.codes[-1]}"


@dataclass
class DoctorState:
    intervals: List[Tuple[datetime, datetime]] = field(default_factory=list)
    total_hours: int = 0
    total_shifts: int = 0
    weekly_hours: Dict[Tuple[int, int], int] = field(default_factory=dict)
    weekly_days: Dict[Tuple[int, int], int] = field(default_factory=dict)
    night_shifts: int = 0
    weekend_shifts: int = 0
    consecutive_night_days: int = 0
    consecutive_work_days: int = 0
    last_night_date: Optional[date] = None
    last_work_date: Optional[date] = None
    shift_bucket_counts: Dict[str, int] = field(default_factory=dict)
    # Historique (jour, heures, nuit) des 28 derniers jours glissants, pour
    # le calcul de fatigue cumulée (voir planning.ai.fatigue_simulator).
    recent_shifts: List[Tuple[date, int, bool]] = field(default_factory=list)


@dataclass
class Constraints:
    # Contraintes légales / métier
    min_rest_hours: int = 11
    max_weekly_hours: int = 40
    max_work_days_per_week: int = 5
    max_consecutive_night_days: int = 2
    max_consecutive_work_days: int = 5

    # Nouveau modèle demandé
    active_doctors_count: int = 20
    target_monthly_hours_per_doctor: int = 160
    hours_per_doctor_per_day: int = 8
    block_hours: int = 4

    # Spécialités : favorisées mais non bloquantes par défaut
    strict_specialty: bool = False

    # Pondérations d'équité
    penalty_specialty_mismatch: int = 250
    penalty_night_shift: int = 900
    penalty_weekend_shift: int = 700
    penalty_same_bucket: int = 600

    # Fatigue cumulée (voir planning.ai.fatigue_simulator.FatigueSimulator) :
    # combine charge des 7 derniers jours, des 28 derniers jours et fréquence
    # de nuits récentes en un score 0-1. Auparavant calculée mais jamais
    # utilisée nulle part dans le moteur de planning.
    penalty_fatigue: int = 2000
    fatigue_alert_threshold: float = 0.75


@dataclass
class DayAssignment:
    day: date
    # code de bloc -> liste d'id médecins
    blocks: Dict[str, List[int]]
    # id médecin -> ses 2 blocs de 4h
    shifts: Dict[int, Tuple[str, ...]]


class ConstraintOptimizer:
    """
    Générateur adapté au nouveau besoin :

    - 20 médecins actifs ;
    - 160h/mois par médecin ;
    - maximum 40h/semaine ;
    - 5 affectations de 8h maximum par semaine ;
    - 1 affectation = 8h = 2 blocs consécutifs de 4h ;
    - repos minimum 11h ;
    - plusieurs médecins peuvent être affectés sur le même bloc de 4h ;
    - équité forte entre médecins, nuits, week-ends et types de garde.
    """

    def __init__(
        self,
        *,
        constraints: Optional[Constraints] = None,
        blocks: Optional[List[Block]] = None,
        unavailable: Optional[Dict[int, Dict[str, List[str]]]] = None,
        avoid_night: Optional[Set[int]] = None,
        avoid_weekend: Optional[Set[int]] = None,
        max_trio_candidates: int = 9999,
        use_ai: bool = True,
    ):
        self.c = constraints or Constraints()
        self.blocks = blocks or [Block(code, start, end) for code, start, end in BLOCKS_4H]
        self.block_by_code = {b.code: b for b in self.blocks}
        self.unavailable = unavailable or {}
        self.avoid_night = avoid_night or set()
        self.avoid_weekend = avoid_weekend or set()
        self.max_trio_candidates = max_trio_candidates
        self.use_ai = use_ai
        # Fatigue cumulée par médecin (7/28 jours glissants + fréquence de
        # nuits récentes). Alimenté au fil de la génération, exposé ensuite
        # via get_fatigue_alerts() pour signaler les médecins à risque.
        self.fatigue = FatigueSimulator()
        self._poste_cache: Dict[str, Poste] = {}
        self._medecin_cache: Dict[int, Medecin] = {}

        # Cache des préférences médecin, chargé UNE SEULE FOIS ici plutôt
        # qu'avec une requête DB par candidat/jour/créneau dans
        # _doctor_night_aversion/_doctor_weekend_aversion (des milliers
        # d'allers-retours réseau vers la base en production, cause d'un
        # vrai timeout constaté sur une base distante — invisible en local
        # avec SQLite, où chaque requête est quasi instantanée).
        self._preference_cache: Dict[int, "MedecinPreference"] = {}
        try:
            self._preference_cache = {
                p.medecin_id: p for p in MedecinPreference.objects.all()
            }
        except Exception:
            self._preference_cache = {}

        if len(self.blocks) * self.c.block_hours != 24:
            raise ValueError("Configuration invalide : les blocs doivent couvrir exactement 24h.")

        if self.c.hours_per_doctor_per_day % self.c.block_hours != 0:
            raise ValueError("hours_per_doctor_per_day doit être divisible par block_hours.")

        self.patterns = self._build_shift_patterns()

    def _field_exists(self, model, field_name: str) -> bool:
        return any(field.name == field_name for field in model._meta.get_fields())

    def _safe_text(self, value: str) -> str:
        return (value or "").strip().lower()

    def _safe_bool_attr(self, obj, *names: str) -> bool:
        for name in names:
            if hasattr(obj, name):
                return bool(getattr(obj, name))
        return False

    def _get_or_create_jour(self, d: date) -> Jour:
        existing = Jour.objects.filter(date=d).order_by("id_jour").first()
        if existing:
            return existing
        return Jour.objects.create(date=d)

    def _get_medecin(self, med_id: int) -> Medecin:
        if med_id not in self._medecin_cache:
            self._medecin_cache[med_id] = Medecin.objects.get(id_medecin=med_id)
        return self._medecin_cache[med_id]

    def _find_poste_for_block(self, block: Block) -> Poste:
        if block.code in self._poste_cache:
            return self._poste_cache[block.code]

        qs = Poste.objects.all()

        if self._field_exists(Poste, "heure_debut") and self._field_exists(Poste, "heure_fin"):
            exact = qs.filter(heure_debut=block.start, heure_fin=block.end).first()
            if exact:
                self._poste_cache[block.code] = exact
                return exact

            compatible = qs.filter(heure_debut__lte=block.start).order_by("-heure_debut", "id_poste").first()
            if compatible:
                self._poste_cache[block.code] = compatible
                return compatible

        first = qs.order_by("id_poste").first()
        if not first:
            raise RuntimeError("Aucun poste en base. Crée au moins un poste avant de générer le planning.")

        self._poste_cache[block.code] = first
        return first

    def _build_shift_patterns(self) -> List[ShiftPattern]:
        per_shift = self.c.hours_per_doctor_per_day // self.c.block_hours
        patterns: List[ShiftPattern] = []

        for start in range(0, len(self.blocks), per_shift):
            codes = tuple(b.code for b in self.blocks[start:start + per_shift])
            if len(codes) == per_shift:
                patterns.append(ShiftPattern(codes=codes, start_index=start))

        if not patterns:
            raise ValueError("Impossible de construire les gardes avec ces paramètres.")

        return patterns

    def _pattern_start_dt(self, d: date, pattern: ShiftPattern) -> datetime:
        return self.block_by_code[pattern.codes[0]].start_dt(d)

    def _pattern_end_dt(self, d: date, pattern: ShiftPattern) -> datetime:
        return self.block_by_code[pattern.codes[-1]].end_dt(d)

    def _pattern_has_night(self, pattern: ShiftPattern) -> bool:
        return any(code in NIGHT_BLOCK_CODES for code in pattern.codes)

    def _pattern_bucket(self, pattern: ShiftPattern) -> str:
        if pattern.codes == ("00-04", "04-08"):
            return "nuit"
        if pattern.codes == ("08-12", "12-16"):
            return "jour"
        if pattern.codes == ("16-20", "20-24"):
            return "soir"
        return "-".join(pattern.codes)

    def _is_weekend(self, d: date) -> bool:
        return d.weekday() >= 5

    def _week_key(self, d: date) -> Tuple[int, int]:
        iso = d.isocalendar()
        return iso.year, iso.week

    def _hours_between(self, start: datetime, end: datetime) -> int:
        return int((end - start).total_seconds() // 3600)

    def _merge_db_indisponibilites(self, first: date, last: date) -> None:
        try:
            qs = Indisponibilite.objects.filter(
                is_active=True,
                date_debut__lte=last,
                date_fin__gte=first,
            ).values_list("medecin_id", "date_debut", "date_fin")
        except Exception:
            return

        all_codes = [block.code for block in self.blocks]

        for med_id, start, end in qs:
            cur = max(start, first)
            stop = min(end, last)
            while cur <= stop:
                self.unavailable.setdefault(int(med_id), {})[cur.isoformat()] = list(all_codes)
                cur += timedelta(days=1)

    def _is_unavailable(self, med_id: int, d: date, block_code: str) -> bool:
        by_day = self.unavailable.get(med_id, {}).get(d.isoformat())
        return bool(by_day and block_code in set(by_day))

    def _pattern_available(self, med_id: int, d: date, pattern: ShiftPattern) -> bool:
        return not any(self._is_unavailable(med_id, d, code) for code in pattern.codes)

    def _interval_respects_rest(self, intervals: List[Tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
        min_rest = timedelta(hours=self.c.min_rest_hours)

        for existing_start, existing_end in intervals:
            if start < existing_end and existing_start < end:
                return False
            if existing_end <= start and start - existing_end < min_rest:
                return False
            if end <= existing_start and existing_start - end < min_rest:
                return False

        return True

    def _weekly_ok(self, state: DoctorState, d: date) -> bool:
        week = self._week_key(d)
        return state.weekly_hours.get(week, 0) + self.c.hours_per_doctor_per_day <= self.c.max_weekly_hours

    def _weekly_days_ok(self, state: DoctorState, d: date) -> bool:
        week = self._week_key(d)
        return state.weekly_days.get(week, 0) + 1 <= self.c.max_work_days_per_week

    def _monthly_ok(self, state: DoctorState) -> bool:
        # 160h/mois est un objectif d'équité, pas une limite bloquante.
        # Les limites strictes restent :
        # - maximum 40h/semaine ;
        # - maximum 5 jours/semaine ;
        # - repos minimum 11h ;
        # - indisponibilités.
        return True

    def _consecutive_work_ok(self, state: DoctorState, d: date) -> bool:
        if state.last_work_date is None:
            return True
        if state.last_work_date == d - timedelta(days=1):
            return state.consecutive_work_days + 1 <= self.c.max_consecutive_work_days
        return True

    def _night_sequence_ok(self, state: DoctorState, d: date, pattern: ShiftPattern) -> bool:
        if not self._pattern_has_night(pattern):
            return True
        if state.last_night_date == d - timedelta(days=1):
            return state.consecutive_night_days + 1 <= self.c.max_consecutive_night_days
        return True

    def _required_specialty_tokens(self, poste_name: str) -> Tuple[str, ...]:
        text = self._safe_text(poste_name)
        for keyword, tokens in SPECIALTY_RULES.items():
            if keyword in text:
                return tokens
        return tuple()

    def _doctor_matches_specialty(self, med_id: int, tokens: Tuple[str, ...]) -> bool:
        if not tokens:
            return True

        try:
            medecin = self._get_medecin(med_id)
        except Exception:
            return False

        speciality = self._safe_text(getattr(medecin, "specialite", "") or "")
        return any(token in speciality for token in tokens)

    def _pattern_specialty_ok(self, med_id: int, pattern: ShiftPattern) -> bool:
        for code in pattern.codes:
            poste = self._find_poste_for_block(self.block_by_code[code])
            tokens = self._required_specialty_tokens(poste.nom or "")
            if tokens and not self._doctor_matches_specialty(med_id, tokens):
                return False
        return True

    def _doctor_night_aversion(self, med_id: int) -> float:
        """Score d'aversion nuit (0.0 à 1.0), combinant préférence déclarée
        et aversion apprise (planning.ai.preference_model). Remplace
        l'ancien booléen figé par un score continu : un médecin avec une
        aversion apprise modérée (0.4) est pénalisé plus fortement qu'un
        médecin neutre, mais moins qu'un médecin ayant explicitement
        déclaré vouloir éviter les nuits (1.0).
        """
        if med_id in self.avoid_night:
            return 1.0
        preference = self._preference_cache.get(med_id)
        if preference is not None:
            return preference.effective_night_aversion
        try:
            medecin = self._get_medecin(med_id)
        except Exception:
            return 0.0
        return 1.0 if self._safe_bool_attr(medecin, "avoid_night", "eviter_nuit", "evite_nuit", "prefere_pas_nuit") else 0.0

    def _doctor_weekend_aversion(self, med_id: int) -> float:
        """Score d'aversion week-end (0.0 à 1.0), voir _doctor_night_aversion."""
        if med_id in self.avoid_weekend:
            return 1.0
        preference = self._preference_cache.get(med_id)
        if preference is not None:
            return preference.effective_weekend_aversion
        try:
            medecin = self._get_medecin(med_id)
        except Exception:
            return 0.0
        return 1.0 if self._safe_bool_attr(medecin, "avoid_weekend", "eviter_weekend", "weekend_libre") else 0.0

    def _assignment_feasible(self, *, d: date, med_id: int, pattern: ShiftPattern, states: Dict[int, DoctorState]) -> bool:
        state = states[med_id]
        start = self._pattern_start_dt(d, pattern)
        end = self._pattern_end_dt(d, pattern)

        return (
            self._monthly_ok(state)
            and self._pattern_available(med_id, d, pattern)
            and self._interval_respects_rest(state.intervals, start, end)
            and self._weekly_ok(state, d)
            and self._weekly_days_ok(state, d)
            and self._consecutive_work_ok(state, d)
            and self._night_sequence_ok(state, d, pattern)
            and (not self.c.strict_specialty or self._pattern_specialty_ok(med_id, pattern))
        )

    def _pattern_score(self, d: date, med_id: int, pattern: ShiftPattern, states: Dict[int, DoctorState]) -> float:
        state = states[med_id]
        week = self._week_key(d)
        has_night = self._pattern_has_night(pattern)
        is_weekend = self._is_weekend(d)
        bucket = self._pattern_bucket(pattern)

        score = 0.0

        # Priorité aux médecins encore loin de 160h/mois.
        remaining_before = self.c.target_monthly_hours_per_doctor - state.total_hours
        remaining_after = self.c.target_monthly_hours_per_doctor - (state.total_hours + self.c.hours_per_doctor_per_day)
        score -= remaining_before * 1200
        score += abs(remaining_after) * 120

        # Respect de l'équité hebdomadaire.
        score += state.weekly_hours.get(week, 0) * 80
        score += state.weekly_days.get(week, 0) * 220

        # Rotation des types de garde.
        score += state.shift_bucket_counts.get(bucket, 0) * self.c.penalty_same_bucket

        # Équité nuits / week-ends.
        if has_night:
            score += state.night_shifts * self.c.penalty_night_shift
            night_aversion = self._doctor_night_aversion(med_id)
            if night_aversion > 0:
                score += 3000 * night_aversion

        if is_weekend:
            score += state.weekend_shifts * self.c.penalty_weekend_shift
            weekend_aversion = self._doctor_weekend_aversion(med_id)
            if weekend_aversion > 0:
                score += 3000 * weekend_aversion

        # Spécialité favorisée mais non bloquante.
        if not self._pattern_specialty_ok(med_id, pattern):
            score += self.c.penalty_specialty_mismatch

        # Fatigue cumulée (7/28 derniers jours + charge de nuits récentes) :
        # un médecin déjà fatigué est pénalisé, sans être totalement exclu
        # (l'administration garde la main en cas de tension d'effectif).
        fatigue_level = self.fatigue.compute_fatigue(med_id, d)
        score += fatigue_level * self.c.penalty_fatigue

        # Éviter de choisir trop souvent les mêmes médecins au début.
        score += (state.total_shifts ** 2) * 350
        score += state.total_hours * 10

        return score

    def _target_shifts_for_month(self) -> int:
        return self.c.target_monthly_hours_per_doctor // self.c.hours_per_doctor_per_day

    def _select_active_medecins(self) -> List[int]:
        qs = Medecin.objects.all().order_by("id_medecin")

        try:
            field_names = {f.name for f in Medecin._meta.get_fields()}
            if "is_active" in field_names:
                qs = qs.filter(is_active=True)
            elif "actif" in field_names:
                qs = qs.filter(actif=True)
        except Exception:
            pass

        med_ids = list(qs.values_list("id_medecin", flat=True))

        if len(med_ids) < self.c.active_doctors_count:
            raise RuntimeError(
                f"Il faut au moins {self.c.active_doctors_count} médecins actifs. "
                f"Trouvé : {len(med_ids)}."
            )

        return med_ids[:self.c.active_doctors_count]

    def _planned_shifts_per_day(self, first: date, last: date) -> Dict[date, int]:
        nb_days = (last - first).days + 1
        target_total_shifts = self.c.active_doctors_count * self._target_shifts_for_month()

        base = target_total_shifts // nb_days
        extra = target_total_shifts % nb_days

        result: Dict[date, int] = {}
        cur = first
        index = 0

        while cur <= last:
            result[cur] = base + (1 if index < extra else 0)
            cur += timedelta(days=1)
            index += 1

        return result

    def _apply_single_shift_to_states(
        self,
        *,
        d: date,
        med_id: int,
        pattern: ShiftPattern,
        states: Dict[int, DoctorState],
    ) -> None:
        week = self._week_key(d)
        is_weekend = self._is_weekend(d)

        state = states[med_id]
        start = self._pattern_start_dt(d, pattern)
        end = self._pattern_end_dt(d, pattern)
        has_night = self._pattern_has_night(pattern)

        state.intervals.append((start, end))
        state.intervals.sort(key=lambda item: item[0])

        state.total_hours += self.c.hours_per_doctor_per_day
        state.total_shifts += 1
        state.weekly_hours[week] = state.weekly_hours.get(week, 0) + self.c.hours_per_doctor_per_day
        state.weekly_days[week] = state.weekly_days.get(week, 0) + 1

        if state.last_work_date == d - timedelta(days=1):
            state.consecutive_work_days += 1
        else:
            state.consecutive_work_days = 1

        state.last_work_date = d

        if is_weekend:
            state.weekend_shifts += 1

        bucket = self._pattern_bucket(pattern)
        state.shift_bucket_counts[bucket] = state.shift_bucket_counts.get(bucket, 0) + 1

        if has_night:
            state.night_shifts += 1
            if state.last_night_date == d - timedelta(days=1):
                state.consecutive_night_days += 1
            else:
                state.consecutive_night_days = 1
            state.last_night_date = d
        elif state.last_night_date != d:
            state.consecutive_night_days = 0

        # Alimente le simulateur de fatigue avec cette nouvelle affectation
        # (utilisé ensuite par _pattern_score comme pénalité réelle, et par
        # get_fatigue_alerts() pour le reporting administratif).
        self.fatigue.update(med_id, d, self.c.hours_per_doctor_per_day, has_night)

    def _build_day_assignment(
        self,
        d: date,
        med_ids: List[int],
        states: Dict[int, DoctorState],
        needed_shifts: int,
    ) -> DayAssignment:
        selected_today: Set[int] = set()
        blocks: Dict[str, List[int]] = {block.code: [] for block in self.blocks}
        shifts: Dict[int, Tuple[str, ...]] = {}

        for _ in range(needed_shifts):
            best: Optional[Tuple[float, int, ShiftPattern]] = None

            for med_id in med_ids:
                if med_id in selected_today:
                    continue

                for pattern in self.patterns:
                    if not self._assignment_feasible(d=d, med_id=med_id, pattern=pattern, states=states):
                        continue

                    score = self._pattern_score(d, med_id, pattern, states)
                    score += med_id / 1000000

                    if best is None or score < best[0]:
                        best = (score, med_id, pattern)

            if best is None:
                raise RuntimeError(
                    f"Aucune affectation possible le {d.isoformat()} pour atteindre "
                    f"{needed_shifts} gardes. Vérifie absences, repos 11h, max 40h/semaine, "
                    f"max 5 jours/semaine et max {self.c.max_consecutive_work_days} jours consécutifs."
                )

            _, chosen_med_id, chosen_pattern = best
            selected_today.add(chosen_med_id)
            shifts[chosen_med_id] = chosen_pattern.codes

            for code in chosen_pattern.codes:
                blocks.setdefault(code, []).append(chosen_med_id)

            self._apply_single_shift_to_states(
                d=d,
                med_id=chosen_med_id,
                pattern=chosen_pattern,
                states=states,
            )

        return DayAssignment(day=d, blocks=blocks, shifts=shifts)

    def _load_existing_state(self, *, med_ids: List[int], first: date, last: date, replace_mode: str) -> Dict[int, DoctorState]:
        states: Dict[int, DoctorState] = {med_id: DoctorState() for med_id in med_ids}
        lookback = first - timedelta(days=14)

        qs = Affectation.objects.select_related("id_jour", "id_medecin", "id_poste").filter(
            id_jour__date__gte=lookback,
            id_jour__date__lte=last,
        ).order_by("id_jour__date", "heure_debut_effective")

        counted_days: Set[Tuple[int, date]] = set()

        for aff in qs:
            if aff.id_medecin_id not in states or not aff.id_jour or not aff.id_jour.date:
                continue

            d = aff.id_jour.date
            status = aff.statut or ""

            if first <= d <= last:
                if replace_mode == "all":
                    continue
                if replace_mode == "auto_only" and status in AUTO_STATUSES:
                    continue

            if not aff.heure_debut_effective or not aff.heure_fin_effective:
                continue

            start = datetime.combine(d, aff.heure_debut_effective)
            end = datetime.combine(d, aff.heure_fin_effective)
            if end <= start:
                end += timedelta(days=1)

            state = states[aff.id_medecin_id]
            state.intervals.append((start, end))

            # L'historique avant le mois protège uniquement le repos 11h.
            if d < first:
                if state.last_work_date is None or d > state.last_work_date:
                    state.last_work_date = d
                    state.consecutive_work_days = 1

                poste_name = self._safe_text(aff.id_poste.nom if aff.id_poste else "")
                is_night = "nuit" in poste_name or start.hour >= 20 or start.hour < 8

                if is_night:
                    state.last_night_date = d
                    state.consecutive_night_days = 1
                continue

            duration = max(1, self._hours_between(start, end))
            week = self._week_key(d)

            state.total_hours += duration
            state.weekly_hours[week] = state.weekly_hours.get(week, 0) + duration

            if (aff.id_medecin_id, d) not in counted_days:
                state.total_shifts += 1
                state.weekly_days[week] = state.weekly_days.get(week, 0) + 1
                counted_days.add((aff.id_medecin_id, d))

                if state.last_work_date == d - timedelta(days=1):
                    state.consecutive_work_days += 1
                elif state.last_work_date != d:
                    state.consecutive_work_days = 1

                state.last_work_date = d

            poste_name = self._safe_text(aff.id_poste.nom if aff.id_poste else "")
            is_night = "nuit" in poste_name or start.hour >= 20 or start.hour < 8

            if d.weekday() >= 5:
                state.weekend_shifts += 1

            if is_night:
                state.night_shifts += 1
                if state.last_night_date == d - timedelta(days=1):
                    state.consecutive_night_days += 1
                elif state.last_night_date != d:
                    state.consecutive_night_days = 1
                state.last_night_date = d

        for state in states.values():
            state.intervals.sort(key=lambda item: item[0])

        return states

    def _validate_final_equity(self, states: Dict[int, DoctorState]) -> None:
        # Validation non bloquante :
        # l'objectif reste de tendre vers 160h/mois par médecin,
        # mais on ne bloque pas la génération si un médecin finit légèrement
        # en dessous ou au-dessus. La contrainte stricte est 40h/semaine.
        return

    def build_month(self, *, year: int, month: int, replace_mode: str = "auto_only", dry_run: bool = False) -> List[DayAssignment]:
        if replace_mode not in {"none", "auto_only", "all"}:
            raise ValueError("replace_mode doit être : none, auto_only ou all.")

        first = date(year, month, 1)
        last = date(year + (month // 12), ((month % 12) + 1), 1) - timedelta(days=1)

        self._merge_db_indisponibilites(first, last)

        med_ids = self._select_active_medecins()
        states = self._load_existing_state(med_ids=med_ids, first=first, last=last, replace_mode=replace_mode)
        day_targets = self._planned_shifts_per_day(first, last)

        results: List[DayAssignment] = []
        current = first

        while current <= last:
            assignment = self._build_day_assignment(
                current,
                med_ids,
                states,
                needed_shifts=day_targets[current],
            )
            results.append(assignment)
            current += timedelta(days=1)

        self._validate_final_equity(states)

        if not dry_run:
            self._write_assignments(results, replace_mode=replace_mode)

        return results

    def get_fatigue_alerts(self, med_ids: List[int], as_of: date) -> List[Tuple[int, float]]:
        """Médecins dont la fatigue cumulée dépasse le seuil d'alerte à une date donnée.

        Utilisable après build_month() (as_of = dernier jour du mois généré)
        pour signaler à l'administration les médecins à surveiller de près
        le mois suivant. Retourne des paires (id_medecin, score_fatigue)
        triées par fatigue décroissante.
        """
        alerts = [
            (med_id, self.fatigue.compute_fatigue(med_id, as_of))
            for med_id in med_ids
        ]
        alerts = [a for a in alerts if a[1] >= self.c.fatigue_alert_threshold]
        alerts.sort(key=lambda item: item[1], reverse=True)
        return alerts

    @transaction.atomic
    def _write_assignments(self, assignments: List[DayAssignment], replace_mode: str) -> None:
        """Écrit les affectations calculées en base.

        Optimisé pour minimiser les allers-retours réseau vers la base
        (critique sur une base distante comme Neon, où chaque requête
        individuelle coûte ~50-150ms de latence) : auparavant, un
        Affectation.objects.get_or_create() était exécuté pour CHAQUE
        affectation individuelle (potentiellement plusieurs centaines pour
        un mois complet), causant un timeout en production malgré un calcul
        de planning devenu rapide après la correction du cache de
        préférences. Désormais : les jours sont pré-chargés en une seule
        requête, et les nouvelles affectations sont envoyées en une seule
        requête groupée (bulk_create) plutôt qu'une par une.
        """
        if not assignments:
            return

        first = assignments[0].day
        last = assignments[-1].day

        if replace_mode != "none":
            qs = Affectation.objects.filter(id_jour__date__gte=first, id_jour__date__lte=last)
            if replace_mode == "all":
                qs.delete()
            elif replace_mode == "auto_only":
                qs.filter(statut__in=AUTO_STATUSES).delete()

        # Pré-charge/crée tous les Jour nécessaires en une seule fois,
        # plutôt qu'un get_or_create par affectation individuelle.
        all_days = sorted({a.day for a in assignments})
        existing_jours = {j.date: j for j in Jour.objects.filter(date__in=all_days)}
        missing_days = [d for d in all_days if d not in existing_jours]
        if missing_days:
            Jour.objects.bulk_create([Jour(date=d) for d in missing_days], ignore_conflicts=True)
            existing_jours = {j.date: j for j in Jour.objects.filter(date__in=all_days)}

        # Construit la liste complète des affectations à créer, en mémoire.
        to_create: List[Affectation] = []
        keys_to_create: set = set()

        for assignment in assignments:
            jour = existing_jours[assignment.day]

            for code, med_ids in assignment.blocks.items():
                block = self.block_by_code[code]
                poste = self._find_poste_for_block(block)

                for med_id in med_ids:
                    key = (jour.id_jour, poste.id_poste, med_id, block.start, block.end)
                    if key in keys_to_create:
                        continue
                    keys_to_create.add(key)
                    to_create.append(Affectation(
                        id_jour=jour,
                        id_poste=poste,
                        id_medecin_id=med_id,
                        heure_debut_effective=block.start,
                        heure_fin_effective=block.end,
                        statut=AUTO_STATUS,
                    ))

        if replace_mode == "all":
            # Après un qs.delete() ci-dessus, aucun conflit possible : on
            # peut écrire directement en un seul aller-retour, sans vérifier
            # l'existence de chaque ligne individuellement.
            if to_create:
                Affectation.objects.bulk_create(to_create, batch_size=500)
            return

        # Cas auto_only / none : certaines lignes peuvent déjà exister
        # (non supprimées ci-dessus). On récupère les clés déjà présentes
        # en UNE requête, puis on ne crée que ce qui manque réellement.
        existing_keys = set(
            Affectation.objects
            .filter(id_jour__date__gte=first, id_jour__date__lte=last)
            .values_list("id_jour_id", "id_poste_id", "id_medecin_id", "heure_debut_effective", "heure_fin_effective")
        )

        truly_new = [
            aff for aff in to_create
            if (aff.id_jour_id, aff.id_poste_id, aff.id_medecin_id, aff.heure_debut_effective, aff.heure_fin_effective) not in existing_keys
        ]

        if truly_new:
            Affectation.objects.bulk_create(truly_new, batch_size=500)

        # Met à jour le statut des affectations existantes issues d'une
        # génération automatique précédente, en une seule requête groupée.
        to_update_keys = [
            (aff.id_jour_id, aff.id_poste_id, aff.id_medecin_id, aff.heure_debut_effective, aff.heure_fin_effective)
            for aff in to_create
        ]
        if to_update_keys:
            (
                Affectation.objects
                .filter(id_jour__date__gte=first, id_jour__date__lte=last, statut__in=AUTO_STATUSES)
                .update(statut=AUTO_STATUS)
            )
