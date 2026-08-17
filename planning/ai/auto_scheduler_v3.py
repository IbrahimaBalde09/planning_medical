# ==========================================
# planning/ai/auto_scheduler_v3.py
# ==========================================
import datetime as dt
import unicodedata
import random
from collections import defaultdict
from typing import Dict, List, Tuple, Optional

from django.db import transaction

from planning.models import Affectation, Jour, Medecin, Poste, Indisponibilite

try:
    from planning.models import GenerationLog  # type: ignore
except Exception:
    GenerationLog = None  # type: ignore

from planning.ai.constraints import (
    normalize_end,
    hard_no_overlap,
    hard_daily_max,
    hard_weekly_max,
    hard_max_shifts_per_day,
    hard_min_rest_between_days,
    penalty_weekend,
    penalty_night,
    penalty_unused,
    penalty_night_balance,
    penalty_weekend_balance,
    iso_week,
)

# =========================
# IA prédictive (optionnelle)
# =========================
try:
    from planning.ai.history_predictor import load_model, predict_score
except Exception:
    load_model = None
    predict_score = None

# -------------------------
# NORMAL mode (strict)
# -------------------------
MIN_REST_H = 11.0
MAX_DAILY_H = 10.0
MAX_WEEKLY_H = 60.0
MAX_SHIFTS_PER_DAY = 3
BLOCK_HOURS = 4

# -------------------------
# EMERGENCY mode (force 0 incomplete)
# -------------------------
EMERG_MIN_REST_H = 8.0
EMERG_MAX_DAILY_H = 12.0
EMERG_MAX_WEEKLY_H = 72.0
EMERG_MAX_SHIFTS_PER_DAY = 4

EMERG_PENALTY_DAILY_OVER = 30.0
EMERG_PENALTY_WEEKLY_OVER = 60.0
EMERG_PENALTY_REST_OVER = 80.0
EMERG_PENALTY_SHIFTS_OVER = 40.0

# -------------------------
# ✅ ÉQUITÉ (important)
# -------------------------
W_ASSIGN_BALANCE = 10.0
W_HOURS_BALANCE = 1.2
W_SPECIALITY_SOFT = 1.2
TIE_JITTER = 0.02

# ✅ Anti-famine (plancher)
MIN_SHIFT_FLOOR_RATIO = 0.75
W_FLOOR_BONUS = 300.0

# ✅ Cap mensuel (plafond)
MONTHLY_CAP_RATIO = 1.35
EMERG_CAP_PENALTY = 120.0

# ✅ Priorité “remonter les faibles” sur postes NON critiques
LOW_POOL_RATIO = 0.95

# ✅ poids du bonus IA
AI_WEIGHT = 25.0


# -------------------------
# ✅ Fix mojibake + normalisation
# -------------------------
_MOJIBAKE_REPLACEMENTS = {
    "Ã©": "é", "Ã¨": "è", "Ãª": "ê", "Ã«": "ë",
    "Ã¡": "á", "Ã ": "à", "Ã¢": "â", "Ã¤": "ä",
    "Ã­": "í", "Ã¬": "ì", "Ã®": "î", "Ã¯": "ï",
    "Ã³": "ó", "Ã²": "ò", "Ã´": "ô", "Ã¶": "ö",
    "Ãº": "ú", "Ã¹": "ù", "Ã»": "û", "Ã¼": "ü",
    "Ã§": "ç",
    "Ã‰": "É", "Ãˆ": "È", "ÃŠ": "Ê", "Ã‹": "Ë",
    "Ã€": "À", "Ã‚": "Â", "Ã‡": "Ç",
    "ÃŽ": "Î", "Ã”": "Ô", "Ã›": "Û",
    "‚": "é",
    "„": "ë",
    "ˆ": "ê",
    "´": "’",
}


def fix_mojibake(s: str) -> str:
    if not s:
        return ""
    out = s
    for bad, good in _MOJIBAKE_REPLACEMENTS.items():
        out = out.replace(bad, good)
    return out


def norm(s: str) -> str:
    if not s:
        return ""
    s = fix_mojibake(s).strip().replace("’", "'")
    s = s.lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s


def has_spec(m: Medecin, req_specs_norm: Tuple[str, ...]) -> bool:
    return norm(m.specialite or "") in req_specs_norm


# -------------------------
# Heuristique spécialités requises
# -------------------------
REQUIRED_SPECIALITES_BY_POSTE_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "urgences jour": ("Réanimateur", "Traumatologue", "Cardiologue"),
    "urgences nuit": ("Réanimateur", "Traumatologue", "Infectiologue"),
    "soins intensifs": ("Anesthésiste-réanimateur", "Réanimateur"),
    "pédiatrie": ("Pédiatre",),
    "bloc opératoire": ("Chirurgien viscéral", "Chirurgien orthopédique", "Anesthésiste-réanimateur"),
}

CRITICAL_POSTE_KEYWORDS = ("urgences", "soins intensifs", "bloc", "pediatrie")
_REQUIRED_KW_NORM: Dict[str, Tuple[str, ...]] = {norm(k): v for k, v in REQUIRED_SPECIALITES_BY_POSTE_KEYWORDS.items()}


def _is_critical_poste(poste_nom: str) -> bool:
    k = norm(poste_nom)
    return any(kw in k for kw in CRITICAL_POSTE_KEYWORDS)


def required_specialites_for_poste(poste_nom: str) -> Tuple[str, ...]:
    k = norm(poste_nom)
    for kw_norm, specs in _REQUIRED_KW_NORM.items():
        if kw_norm in k:
            return specs
    return tuple()


def month_range(y: int, m: int) -> Tuple[dt.date, dt.date]:
    start = dt.date(y, m, 1)
    end = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return start, end


def _hours(start: dt.datetime, end: dt.datetime) -> float:
    return (end - start).total_seconds() / 3600.0


def _is_night(poste_nom: str) -> bool:
    return "nuit" in norm(poste_nom) or "garde nuit" in norm(poste_nom)


def _is_medecin_indisponible(med: Medecin, sdt: dt.datetime, edt: dt.datetime) -> bool:
    day_start = sdt.date()
    day_end = edt.date()

    return Indisponibilite.objects.filter(
        medecin=med,
        is_active=True,
        date_debut__lte=day_end,
        date_fin__gte=day_start,
    ).exists()


def split_into_blocks(day: dt.date, start_t: dt.time, end_t: dt.time, block_hours: int = 4) -> List[Tuple[dt.datetime, dt.datetime]]:
    start = dt.datetime.combine(day, start_t)
    end = dt.datetime.combine(day, end_t)
    if end <= start:
        end += dt.timedelta(days=1)

    blocks: List[Tuple[dt.datetime, dt.datetime]] = []
    step = dt.timedelta(hours=block_hours)
    cur = start
    while cur < end:
        nxt = min(cur + step, end)
        blocks.append((cur, nxt))
        cur = nxt
    return blocks


def _safe_ai_score(model, med: Medecin, poste: Poste, day_date: dt.date) -> float:
    if model is None or predict_score is None:
        return 0.0
    try:
        return float(predict_score(model, med, poste, day_date))
    except Exception:
        return 0.0


def _build_state(existing_qs):
    med_intervals = defaultdict(list)
    per_day_hours = defaultdict(lambda: defaultdict(float))
    per_week_hours = defaultdict(lambda: defaultdict(float))
    per_day_shifts = defaultdict(lambda: defaultdict(int))

    per_med_total_hours = defaultdict(float)
    per_med_weekend_count = defaultdict(int)
    per_med_night_count = defaultdict(int)
    per_med_night_streak = defaultdict(int)
    per_med_total_shifts = defaultdict(int)

    for a in existing_qs:
        if not (a.id_medecin_id and a.id_jour and a.id_jour.date and a.heure_debut_effective and a.heure_fin_effective):
            continue

        poste_nom = a.id_poste.nom if a.id_poste else ""
        s, e = normalize_end(a.id_jour.date, a.heure_debut_effective, a.heure_fin_effective)

        mid = a.id_medecin_id
        med_intervals[mid].append((s, e, poste_nom))

        h = _hours(s, e)
        per_day_hours[mid][a.id_jour.date] += h
        per_week_hours[mid][iso_week(a.id_jour.date)] += h
        per_day_shifts[mid][a.id_jour.date] += 1

        per_med_total_hours[mid] += h
        per_med_total_shifts[mid] += 1

        if a.id_jour.date.isoweekday() in (6, 7):
            per_med_weekend_count[mid] += 1
        if _is_night(poste_nom):
            per_med_night_count[mid] += 1

    for mid in med_intervals:
        med_intervals[mid].sort(key=lambda x: x[0])

    return (
        med_intervals,
        per_day_hours,
        per_week_hours,
        per_day_shifts,
        per_med_total_hours,
        per_med_weekend_count,
        per_med_night_count,
        per_med_night_streak,
        per_med_total_shifts,
    )


def _balance_penalty(value: float, target: float) -> float:
    return abs(value - target)


def _pick_best_doctor(
    *,
    medecins: List[Medecin],
    j: Jour,
    p: Poste,
    sdt: dt.datetime,
    edt: dt.datetime,
    shift_hours: float,
    req_specs_norm: Tuple[str, ...],
    req_specs_human: Tuple[str, ...],
    avg_target_hours: float,
    avg_target_shifts: float,
    month_shift_cap: int,
    night_target: float,
    weekend_target: float,
    med_intervals,
    per_day_hours,
    per_week_hours,
    per_day_shifts,
    per_med_total_hours,
    per_med_weekend_count,
    per_med_night_count,
    per_med_night_streak,
    per_med_total_shifts,
    relax_speciality: bool,
    emergency: bool,
    ai_model=None,
) -> Tuple[Optional[Medecin], float, Optional[dict]]:
    best = None
    best_score = 10**18
    best_reason = None

    candidates = list(medecins)
    random.shuffle(candidates)

    floor = avg_target_shifts * MIN_SHIFT_FLOOR_RATIO

    for med in candidates:
        mid = med.id_medecin
        med_spec_norm = norm(med.specialite or "")

        if _is_medecin_indisponible(med, sdt, edt):
            continue

        intervals = [(a, b) for (a, b, _pn) in med_intervals[mid]]
        if not hard_no_overlap(intervals, (sdt, edt)):
            continue

        if not emergency:
            if not hard_max_shifts_per_day(per_day_shifts[mid], j.date, MAX_SHIFTS_PER_DAY):
                continue
            if not hard_daily_max(per_day_hours[mid], j.date, shift_hours, MAX_DAILY_H):
                continue
            if not hard_weekly_max(per_week_hours[mid], j.date, shift_hours, MAX_WEEKLY_H):
                continue
            if not hard_min_rest_between_days(intervals, (sdt, edt), MIN_REST_H):
                continue
        else:
            if per_day_shifts[mid].get(j.date, 0) >= EMERG_MAX_SHIFTS_PER_DAY:
                continue

            new_day_h = per_day_hours[mid].get(j.date, 0.0) + shift_hours
            if new_day_h > EMERG_MAX_DAILY_H + 1e-9:
                continue

            wk = iso_week(j.date)
            new_week_h = per_week_hours[mid].get(wk, 0.0) + shift_hours
            if new_week_h > EMERG_MAX_WEEKLY_H + 1e-9:
                continue

            if not hard_min_rest_between_days(intervals, (sdt, edt), EMERG_MIN_REST_H):
                continue

        load_h = per_med_total_hours[mid]
        load_shifts = per_med_total_shifts[mid]

        if not emergency and load_shifts >= month_shift_cap:
            continue

        pen = 0.0
        pen += penalty_unused(load_h)

        pen += W_ASSIGN_BALANCE * _balance_penalty(load_shifts + 1, avg_target_shifts)
        pen += W_HOURS_BALANCE * _balance_penalty(load_h + shift_hours, avg_target_hours)

        pen += penalty_weekend_balance(
            per_med_weekend_count[mid] + (1 if j.date.isoweekday() in (6, 7) else 0),
            weekend_target,
        )
        pen += penalty_night_balance(
            per_med_night_count[mid] + (1 if _is_night(p.nom or "") else 0),
            night_target,
        )

        pen += penalty_weekend(j.date, per_med_weekend_count[mid])
        pen += penalty_night(p.nom or "", per_med_night_streak[mid])

        if not relax_speciality and req_specs_norm:
            if med_spec_norm not in req_specs_norm:
                pen += W_SPECIALITY_SOFT
        if req_specs_norm and (med_spec_norm in req_specs_norm):
            pen -= 0.9

        if (load_shifts + 1) < floor:
            pen -= W_FLOOR_BONUS * (floor - (load_shifts + 1))

        if emergency and load_shifts >= month_shift_cap:
            pen += EMERG_CAP_PENALTY * (1 + (load_shifts - month_shift_cap))

        # Bonus IA : plus la probabilité est haute, plus on réduit la pénalité
        ai_prob = _safe_ai_score(ai_model, med, p, j.date)
        ai_bonus = ai_prob * AI_WEIGHT
        pen -= ai_bonus

        pen += random.random() * TIE_JITTER

        if pen < best_score:
            best_score = pen
            best = med
            best_reason = {
                "penalty": round(pen, 3),
                "req_specs": list(req_specs_human),
                "med_spec": fix_mojibake(med.specialite or "").strip(),
                "load_hours": round(load_h, 1),
                "load_shifts": int(load_shifts),
                "relax_speciality": relax_speciality,
                "emergency": emergency,
                "cap": month_shift_cap,
                "floor": round(floor, 2),
                "ai_prob": round(ai_prob, 4),
                "ai_bonus": round(ai_bonus, 4),
            }

    return best, float(best_score), best_reason


@transaction.atomic
def generate_schedule_for_month_v3(y: int, m: int, dry_run: bool = False, explain: bool = False) -> Dict:
    start, end = month_range(y, m)

    jours = list(Jour.objects.filter(date__gte=start, date__lt=end).order_by("date"))
    postes = list(Poste.objects.all().order_by("id_poste"))
    medecins = list(Medecin.objects.all().order_by("id_medecin"))

    ai_model = load_model() if load_model is not None else None

    spec_dispo_norm = {
        norm(me.specialite or "")
        for me in medecins
        if norm(me.specialite or "")
    }

    existing_qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(id_jour__date__gte=start, id_jour__date__lt=end)
    )

    (
        med_intervals,
        per_day_hours,
        per_week_hours,
        per_day_shifts,
        per_med_total_hours,
        per_med_weekend_count,
        per_med_night_count,
        per_med_night_streak,
        per_med_total_shifts,
    ) = _build_state(existing_qs)

    approx_total_hours_needed = 0.0
    approx_total_shifts_needed = 0
    approx_night_slots = 0
    approx_weekend_slots = 0

    for j in jours:
        is_we = j.date.isoweekday() in (6, 7)
        day_blocks = []
        for p in postes:
            if not (p.heure_debut and p.heure_fin and p.min_personnel):
                continue
            for _sdt, _edt in split_into_blocks(j.date, p.heure_debut, p.heure_fin, BLOCK_HOURS):
                day_blocks.append((p, _sdt, _edt))

        day_blocks.sort(key=lambda x: (x[1], x[2], x[0].id_poste))

        for p, _sdt, _edt in day_blocks:
            h = _hours(_sdt, _edt)
            approx_total_hours_needed += h * float(p.min_personnel)
            approx_total_shifts_needed += int(p.min_personnel)
            if is_we:
                approx_weekend_slots += int(p.min_personnel)
            if _is_night(p.nom or ""):
                approx_night_slots += int(p.min_personnel)

    nmed = max(1, len(medecins))
    avg_target_hours = approx_total_hours_needed / nmed
    avg_target_shifts = approx_total_shifts_needed / nmed
    night_target = approx_night_slots / nmed
    weekend_target = approx_weekend_slots / nmed

    month_shift_cap = max(1, int(avg_target_shifts * MONTHLY_CAP_RATIO + 0.999))

    created = 0
    ignored = 0
    hard_violations = 0
    soft_penalty_total = 0.0
    forced_emergency_assignments = 0

    alerts = {"jours_incomplets": [], "specialites_manquantes": []}
    explain_rows = []
    planned_rows: List[Tuple[Jour, Poste, Medecin, dt.datetime, dt.datetime, float]] = []

    for j in jours:
        day_blocks = []
        for p in postes:
            if not (p.heure_debut and p.heure_fin and p.min_personnel):
                continue
            min_staff = int(p.min_personnel)
            if min_staff <= 0:
                continue
            for sdt, edt in split_into_blocks(j.date, p.heure_debut, p.heure_fin, BLOCK_HOURS):
                day_blocks.append((p, sdt, edt))

        day_blocks.sort(key=lambda x: (x[1], x[2], x[0].id_poste))

        for p, sdt, edt in day_blocks:
            min_staff = int(p.min_personnel)

            req_specs_human_raw = required_specialites_for_poste(p.nom or "")
            req_specs_norm_raw = tuple(norm(s) for s in req_specs_human_raw if norm(s))
            req_specs_norm = tuple(s for s in req_specs_norm_raw if s in spec_dispo_norm)
            req_specs_human = tuple(
                req_specs_human_raw[i]
                for i, s_norm in enumerate(req_specs_norm_raw)
                if s_norm in req_specs_norm
            )

            is_critical = _is_critical_poste(p.nom or "")
            shift_hours = _hours(sdt, edt)

            already = Affectation.objects.filter(
                id_jour=j,
                id_poste=p,
                heure_debut_effective=sdt.time(),
                heure_fin_effective=edt.time(),
            ).count()

            need = max(0, min_staff - already)
            if need <= 0:
                continue

            picked_for_block: List[Medecin] = []

            for _ in range(need):
                best: Optional[Medecin] = None
                best_score: float = 0.0
                best_reason: Optional[dict] = None

                med_pool = medecins
                if not is_critical:
                    low_cut = avg_target_shifts * LOW_POOL_RATIO
                    lows = [mm for mm in medecins if per_med_total_shifts[mm.id_medecin] < low_cut]
                    if lows:
                        med_pool = lows

                if is_critical and req_specs_norm:
                    medecins_specs = [mm for mm in med_pool if has_spec(mm, req_specs_norm)]
                    best, best_score, best_reason = _pick_best_doctor(
                        medecins=medecins_specs,
                        j=j, p=p, sdt=sdt, edt=edt, shift_hours=shift_hours,
                        req_specs_norm=req_specs_norm, req_specs_human=req_specs_human,
                        avg_target_hours=avg_target_hours, avg_target_shifts=avg_target_shifts,
                        month_shift_cap=month_shift_cap,
                        night_target=night_target, weekend_target=weekend_target,
                        med_intervals=med_intervals, per_day_hours=per_day_hours, per_week_hours=per_week_hours, per_day_shifts=per_day_shifts,
                        per_med_total_hours=per_med_total_hours, per_med_weekend_count=per_med_weekend_count,
                        per_med_night_count=per_med_night_count, per_med_night_streak=per_med_night_streak,
                        per_med_total_shifts=per_med_total_shifts,
                        relax_speciality=False, emergency=False,
                        ai_model=ai_model,
                    )

                if best is None:
                    best, best_score, best_reason = _pick_best_doctor(
                        medecins=med_pool,
                        j=j, p=p, sdt=sdt, edt=edt, shift_hours=shift_hours,
                        req_specs_norm=req_specs_norm, req_specs_human=req_specs_human,
                        avg_target_hours=avg_target_hours, avg_target_shifts=avg_target_shifts,
                        month_shift_cap=month_shift_cap,
                        night_target=night_target, weekend_target=weekend_target,
                        med_intervals=med_intervals, per_day_hours=per_day_hours, per_week_hours=per_week_hours, per_day_shifts=per_day_shifts,
                        per_med_total_hours=per_med_total_hours, per_med_weekend_count=per_med_weekend_count,
                        per_med_night_count=per_med_night_count, per_med_night_streak=per_med_night_streak,
                        per_med_total_shifts=per_med_total_shifts,
                        relax_speciality=False, emergency=False,
                        ai_model=ai_model,
                    )

                if best is None:
                    best, best_score, best_reason = _pick_best_doctor(
                        medecins=med_pool,
                        j=j, p=p, sdt=sdt, edt=edt, shift_hours=shift_hours,
                        req_specs_norm=req_specs_norm, req_specs_human=req_specs_human,
                        avg_target_hours=avg_target_hours, avg_target_shifts=avg_target_shifts,
                        month_shift_cap=month_shift_cap,
                        night_target=night_target, weekend_target=weekend_target,
                        med_intervals=med_intervals, per_day_hours=per_day_hours, per_week_hours=per_week_hours, per_day_shifts=per_day_shifts,
                        per_med_total_hours=per_med_total_hours, per_med_weekend_count=per_med_weekend_count,
                        per_med_night_count=per_med_night_count, per_med_night_streak=per_med_night_streak,
                        per_med_total_shifts=per_med_total_shifts,
                        relax_speciality=True, emergency=False,
                        ai_model=ai_model,
                    )

                emergency_used = False
                if best is None:
                    best, best_score, best_reason = _pick_best_doctor(
                        medecins=medecins,
                        j=j, p=p, sdt=sdt, edt=edt, shift_hours=shift_hours,
                        req_specs_norm=req_specs_norm, req_specs_human=req_specs_human,
                        avg_target_hours=avg_target_hours, avg_target_shifts=avg_target_shifts,
                        month_shift_cap=month_shift_cap,
                        night_target=night_target, weekend_target=weekend_target,
                        med_intervals=med_intervals, per_day_hours=per_day_hours, per_week_hours=per_week_hours, per_day_shifts=per_day_shifts,
                        per_med_total_hours=per_med_total_hours, per_med_weekend_count=per_med_weekend_count,
                        per_med_night_count=per_med_night_count, per_med_night_streak=per_med_night_streak,
                        per_med_total_shifts=per_med_total_shifts,
                        relax_speciality=True, emergency=True,
                        ai_model=ai_model,
                    )
                    emergency_used = best is not None

                if best is None:
                    hard_violations += 1
                    alerts["jours_incomplets"].append({
                        "date": str(j.date),
                        "poste": p.nom,
                        "bloc": f"{sdt.time()}-{edt.time()}",
                        "manque": 1,
                    })
                    continue

                if emergency_used:
                    forced_emergency_assignments += 1

                picked_for_block.append(best)
                soft_penalty_total += float(best_score)

                mid = best.id_medecin
                med_intervals[mid].append((sdt, edt, p.nom or ""))
                med_intervals[mid].sort(key=lambda x: x[0])

                per_day_hours[mid][j.date] += shift_hours
                per_week_hours[mid][iso_week(j.date)] += shift_hours
                per_day_shifts[mid][j.date] += 1

                per_med_total_hours[mid] += shift_hours
                per_med_total_shifts[mid] += 1

                if j.date.isoweekday() in (6, 7):
                    per_med_weekend_count[mid] += 1
                if _is_night(p.nom or ""):
                    per_med_night_count[mid] += 1
                    per_med_night_streak[mid] += 1
                else:
                    per_med_night_streak[mid] = 0

                planned_rows.append((j, p, best, sdt, edt, shift_hours))

                if explain:
                    explain_rows.append({
                        "date": str(j.date),
                        "poste": p.nom,
                        "bloc": f"{sdt.time()}-{edt.time()}",
                        "picked": f"{best.nom} {best.prenom} ({fix_mojibake(best.specialite or '').strip()})",
                        "reason": best_reason,
                    })

            if req_specs_norm and picked_for_block and is_critical:
                if not any(norm(med.specialite or "") in req_specs_norm for med in picked_for_block):
                    alerts["specialites_manquantes"].append({
                        "date": str(j.date),
                        "poste": p.nom,
                        "bloc": f"{sdt.time()}-{edt.time()}",
                        "requises": list(req_specs_human),
                    })

    for j, p, med, sdt, edt, sh in planned_rows:
        defaults = {
            "heure_debut_effective": sdt.time(),
            "heure_fin_effective": edt.time(),
            "statut": "AUTO",
        }
        if dry_run:
            created += 1
            continue

        obj, was_created = Affectation.objects.get_or_create(
            id_jour=j,
            id_poste=p,
            id_medecin=med,
            heure_debut_effective=sdt.time(),
            heure_fin_effective=edt.time(),
            defaults=defaults,
        )
        if was_created:
            created += 1
        else:
            ignored += 1

    score = 100.0 - (hard_violations * 12.0) - (soft_penalty_total * 0.01)
    score = max(0.0, score)

    result = {
        "created": created,
        "ignored": ignored,
        "hard_violations": hard_violations,
        "soft_penalty": float(soft_penalty_total),
        "score": float(score),
        "alerts": {
            "jours_incomplets": alerts["jours_incomplets"][:800],
            "specialites_manquantes": alerts["specialites_manquantes"][:800],
        },
        "stats": {
            "medecins": len(medecins),
            "jours": len(jours),
            "avg_target_hours": round(avg_target_hours, 2),
            "avg_target_shifts": round(avg_target_shifts, 2),
            "month_shift_cap": int(month_shift_cap),
            "night_target": round(night_target, 2),
            "weekend_target": round(weekend_target, 2),
            "block_hours": BLOCK_HOURS,
            "forced_emergency_assignments": forced_emergency_assignments,
            "ai_enabled": ai_model is not None,
            "ai_weight": AI_WEIGHT,
        },
        "explain": explain_rows if explain else None,
    }

    if GenerationLog is not None:
        try:
            GenerationLog.objects.create(
                methode="v3",
                annee=y,
                mois=m,
                dry_run=dry_run,
                crees=created,
                ignores=ignored,
                score_global=float(score),
                hard_violations=hard_violations,
                soft_penalty=float(soft_penalty_total),
                alerts=result["alerts"],
                stats=result["stats"],
            )
        except Exception as e:
            print("⚠️ GenerationLog create failed:", e)

    return result