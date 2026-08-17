import calendar
import csv
import datetime as dt
import json
from io import BytesIO

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.management import call_command
from django.db import connection
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from .forms import (
    AdminPlanningFilterForm,
    AffectationEditForm,
    IndisponibiliteForm,
    IndisponibiliteRefusForm,
    MedecinAdminForm,
    MedecinDeleteForm,
)
from .models import Affectation, Indisponibilite, Jour, Medecin, MedecinAccount, Notification, PlanningLog, Poste

try:
    from planning.ai.history_predictor import load_model, predict_score
except Exception:
    load_model = None
    predict_score = None

try:
    from planning.ai.skill_matrix import compatibility_score_for_doctor
except Exception:
    compatibility_score_for_doctor = None


class CustomLoginView(LoginView):
    template_name = "registration/login.html"


def login_view(request):
    return CustomLoginView.as_view()(request)


def logout_view(request):
    logout(request)
    return redirect("login")


def deconnexion_view(request):
    return logout_view(request)


def _month_range(y: int, m: int):
    start = dt.date(y, m, 1)
    end = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return start, end


def _next_month(y: int, m: int):
    return (y + 1, 1) if m == 12 else (y, m + 1)


def _month_label(y: int, m: int) -> str:
    mois_fr = [
        "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
        "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
    ]
    return f"{mois_fr[m - 1]} {y}"


def _is_manager(user) -> bool:
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def _require_manager(request):
    if not _is_manager(request.user):
        return HttpResponseForbidden("Accès refusé.")
    return None


def _table_exists(table_name: str) -> bool:
    try:
        with connection.cursor() as cursor:
            tables = connection.introspection.table_names(cursor)
        return table_name in tables
    except Exception:
        return False


def _model_table_exists(model) -> bool:
    try:
        return _table_exists(model._meta.db_table)
    except Exception:
        return False


def _planning_tables_ready() -> bool:
    required_models = [Affectation, Medecin, Jour]
    return all(_model_table_exists(model) for model in required_models)


def _safe_text(value):
    if value is None:
        return ""
    text = str(value)
    fixes = {
        "Ã©": "é",
        "Ã¨": "è",
        "Ãª": "ê",
        "Ã«": "ë",
        "Ã ": "à",
        "Ã¢": "â",
        "Ã®": "î",
        "Ã¯": "ï",
        "Ã´": "ô",
        "Ã¶": "ö",
        "Ã¹": "ù",
        "Ã»": "û",
        "Ã¼": "ü",
        "Ã§": "ç",
        "Å“": "œ",
        "Â°": "°",
        "â€™": "'",
        "â€“": "–",
        "â€”": "—",
        "â€¦": "…",
        "‚": "é",
    }
    for bad, good in fixes.items():
        text = text.replace(bad, good)
    return text


def _serialize_indisponibilite(item: Indisponibilite):
    return {
        "id": item.pk,
        "medecin_id": item.medecin_id,
        "medecin_nom": item.medecin.nom if item.medecin else "",
        "medecin_prenom": item.medecin.prenom if item.medecin else "",
        "date_debut": item.date_debut.isoformat() if item.date_debut else None,
        "date_fin": item.date_fin.isoformat() if item.date_fin else None,
        "type_indisponibilite": getattr(item, "type_indisponibilite", ""),
        "raison": getattr(item, "raison", ""),
        "commentaire": getattr(item, "commentaire", ""),
        "is_active": getattr(item, "is_active", True),
    }


def _serialize_affectation(item: Affectation):
    return {
        "id_affectation": item.id_affectation,
        "jour": item.id_jour.date.isoformat() if item.id_jour and item.id_jour.date else None,
        "poste": item.id_poste.nom if item.id_poste else "",
        "medecin_id": item.id_medecin_id,
        "medecin_nom": item.id_medecin.nom if item.id_medecin else "",
        "medecin_prenom": item.id_medecin.prenom if item.id_medecin else "",
        "heure_debut_effective": item.heure_debut_effective.strftime("%H:%M") if item.heure_debut_effective else "",
        "heure_fin_effective": item.heure_fin_effective.strftime("%H:%M") if item.heure_fin_effective else "",
        "statut": item.statut or "",
    }


def _create_planning_log(
    *,
    action: str,
    description: str,
    actor_user=None,
    medecin=None,
    target_type: str = "",
    target_id=None,
    before_data=None,
    after_data=None,
):
    if not _model_table_exists(PlanningLog):
        return

    PlanningLog.objects.create(
        actor_user=actor_user if getattr(actor_user, "is_authenticated", False) else None,
        medecin=medecin,
        action=action,
        target_type=target_type,
        target_id=target_id,
        description=description,
        before_data=before_data,
        after_data=after_data,
    )


def _notify_user(*, user, medecin=None, titre: str, message: str, link: str = "", type_notification: str = "SYSTEM"):
    if not user or not _model_table_exists(Notification):
        return

    Notification.objects.create(
        recipient_user=user,
        medecin=medecin,
        titre=titre,
        message=message,
        link=link or "",
        type_notification=type_notification,
    )


def _notify_medecin_account(*, medecin, titre: str, message: str, link: str = "", type_notification: str = "PLANNING_CHANGE"):
    if not medecin:
        return

    try:
        account = medecin.account_link
    except Exception:
        return

    _notify_user(
        user=account.user,
        medecin=medecin,
        titre=titre,
        message=message,
        link=link,
        type_notification=type_notification,
    )


def _notify_all_admins(*, titre: str, message: str, link: str = "", medecin=None, type_notification: str = "SYSTEM"):
    from django.contrib.auth.models import User

    admin_users = User.objects.filter(
        Q(is_staff=True) | Q(is_superuser=True),
        is_active=True,
    ).distinct()

    for admin_user in admin_users:
        _notify_user(
            user=admin_user,
            medecin=medecin,
            titre=titre,
            message=message,
            link=link,
            type_notification=type_notification,
        )


def _get_user_medecin(user):
    """
    Retourne le médecin lié au compte connecté.

    Correction importante :
    - On privilégie toujours la table MedecinAccount.
    - On évite les recherches approximatives avec icontains.
    - Sinon plusieurs comptes peuvent afficher le planning du même médecin.

    Si aucun lien fiable n'existe, on retourne None.
    Dans ce cas, il faut créer un MedecinAccount pour l'utilisateur.
    """
    if not user.is_authenticated or _is_manager(user):
        return None

    # 1. Cas normal et recommandé : lien officiel compte utilisateur -> médecin.
    try:
        return user.medecin_account.medecin
    except MedecinAccount.DoesNotExist:
        pass
    except AttributeError:
        pass
    except Exception:
        pass

    # 2. Recherche de secours STRICTE uniquement.
    username = (getattr(user, "username", "") or "").strip().lower()
    email = (getattr(user, "email", "") or "").strip().lower()
    first_name = (getattr(user, "first_name", "") or "").strip().lower()
    last_name = (getattr(user, "last_name", "") or "").strip().lower()

    medecins = Medecin.objects.all()

    # Cas first_name + last_name renseignés dans le compte Django.
    if first_name and last_name:
        exact_full_name = medecins.filter(
            Q(nom__iexact=last_name, prenom__iexact=first_name) |
            Q(nom__iexact=first_name, prenom__iexact=last_name)
        )
        if exact_full_name.count() == 1:
            return exact_full_name.first()

    # Cas username = nom exact, seulement s'il n'y a qu'un seul résultat.
    if username:
        exact_by_nom = medecins.filter(nom__iexact=username)
        if exact_by_nom.count() == 1:
            return exact_by_nom.first()

        exact_by_prenom = medecins.filter(prenom__iexact=username)
        if exact_by_prenom.count() == 1:
            return exact_by_prenom.first()

    # Cas username = "nom.prenom", "prenom.nom", "nom_prenom", etc.
    if username:
        normalized_username = (
            username
            .replace(".", " ")
            .replace("_", " ")
            .replace("-", " ")
        )
        parts = [p for p in normalized_username.split() if p]

        if len(parts) >= 2:
            first = parts[0]
            second = parts[1]

            exact_full_name = medecins.filter(
                Q(nom__iexact=first, prenom__iexact=second) |
                Q(nom__iexact=second, prenom__iexact=first)
            )

            if exact_full_name.count() == 1:
                return exact_full_name.first()

    # Cas email = prenom.nom@...
    if email and "@" in email:
        email_name = email.split("@", 1)[0]
        normalized_email_name = (
            email_name
            .replace(".", " ")
            .replace("_", " ")
            .replace("-", " ")
        )
        email_parts = [p for p in normalized_email_name.split() if p]

        if len(email_parts) >= 2:
            first = email_parts[0]
            second = email_parts[1]

            exact_email_match = medecins.filter(
                Q(nom__iexact=first, prenom__iexact=second) |
                Q(nom__iexact=second, prenom__iexact=first)
            )

            if exact_email_match.count() == 1:
                return exact_email_match.first()

    # 3. Aucun lien fiable trouvé.
    # On ne fait PAS de recherche partielle, pour éviter d'afficher
    # le planning d'un autre médecin.
    return None

def _get_user_identity_labels(user):
    if not user.is_authenticated:
        return {"welcome_message": "", "user_role_label": ""}

    if _is_manager(user):
        return {
            "welcome_message": f"Bienvenue {user.username}",
            "user_role_label": "Chef / Admin",
        }

    medecin = _get_user_medecin(user)
    if medecin:
        nom = (medecin.nom or "").strip()
        return {
            "welcome_message": f"Bienvenue Dr {nom}",
            "user_role_label": f"Dr {nom}",
        }

    return {
        "welcome_message": f"Bienvenue {user.username}",
        "user_role_label": "Médecin",
    }


def _get_indisponibilites_for_user(user):
    if not _model_table_exists(Indisponibilite):
        return Indisponibilite.objects.none()

    if _is_manager(user):
        return Indisponibilite.objects.select_related("medecin").order_by("-date_debut", "-created_at")

    medecin = _get_user_medecin(user)
    if medecin is None:
        return Indisponibilite.objects.none()

    return Indisponibilite.objects.select_related("medecin").filter(medecin=medecin).order_by("-date_debut", "-created_at")


def _filter_affectations_for_user(qs, user):
    if _is_manager(user):
        return qs

    medecin = _get_user_medecin(user)
    if medecin is None:
        return qs.none()

    return qs.filter(id_medecin=medecin)


def _filter_logs_for_user(qs, user):
    if _is_manager(user):
        return qs

    medecin = _get_user_medecin(user)
    if medecin is None:
        return qs.none()

    return qs.filter(medecin=medecin)


def _filter_notifications_for_user(qs, user):
    if not user.is_authenticated:
        return qs.none()
    return qs.filter(recipient_user=user)


def _mark_impacted_affectations_for_replanning(medecin, date_debut, date_fin):
    if not _planning_tables_ready():
        return 0

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(
            id_medecin=medecin,
            id_jour__date__gte=date_debut,
            id_jour__date__lte=date_fin,
        )
    )

    count = 0
    for affectation in qs:
        if (affectation.statut or "").upper() != "A_REPLANIFIER":
            affectation.statut = "A_REPLANIFIER"
            affectation.save(update_fields=["statut"])
            count += 1

    return count


def _times_overlap(start1, end1, start2, end2):
    if not start1 or not end1 or not start2 or not end2:
        return True
    return start1 < end2 and start2 < end1


def _medecin_has_overlapping_affectation(medecin, affectation):
    if not _model_table_exists(Affectation):
        return False

    qs = (
        Affectation.objects
        .select_related("id_jour")
        .filter(
            id_medecin=medecin,
            id_jour__date=affectation.id_jour.date,
        )
        .exclude(id_affectation=affectation.id_affectation)
    )

    for existing in qs:
        if _times_overlap(
            existing.heure_debut_effective,
            existing.heure_fin_effective,
            affectation.heure_debut_effective,
            affectation.heure_fin_effective,
        ):
            return True

    return False


def _medecin_has_active_indisponibilite_for_date(medecin, target_date, excluded_indisponibilite_id=None):
    if not _model_table_exists(Indisponibilite):
        return False

    qs = Indisponibilite.objects.filter(
        medecin=medecin,
        date_debut__lte=target_date,
        date_fin__gte=target_date,
    )

    if hasattr(Indisponibilite, "is_active"):
        qs = qs.filter(is_active=True)

    if excluded_indisponibilite_id:
        qs = qs.exclude(pk=excluded_indisponibilite_id)

    return qs.exists()


def _get_impacted_affectations_for_indisponibilite(indisponibilite):
    if not _planning_tables_ready():
        return Affectation.objects.none()

    return (
        Affectation.objects
        .select_related("id_jour", "id_poste", "id_medecin")
        .filter(
            id_medecin=indisponibilite.medecin,
            id_jour__date__gte=indisponibilite.date_debut,
            id_jour__date__lte=indisponibilite.date_fin,
        )
        .order_by("id_jour__date", "heure_debut_effective", "heure_fin_effective", "id_poste__nom")
    )


def _get_available_replacement_candidates(affectation, source_medecin=None, excluded_indisponibilite_id=None):
    """
    Retourne les médecins disponibles pour remplacer une affectation,
    avec un score de recommandation en pourcentage.

    Le score tient compte de :
    - compatibilité de spécialité (matrice nuancée planning.ai.skill_matrix,
      pas un simple "même spécialité = 100%, sinon 65%" comme auparavant) ;
    - score de fiabilité appris par le modèle IA (planning.ai.history_predictor) :
      combine la compatibilité et la stabilité historique (un score élevé
      signifie "candidat fiable, faible risque", pas l'inverse),
      le même modèle que celui utilisé pour l'affectation initiale : c'est cette
      fonction, appelée par les vues réelles de remplacement, qui bénéficie
      désormais du modèle IA — pas planning/services/replacement_engine.py, qui
      n'est en réalité jamais importé par ce module (voir legacy/ pour référence) ;
    - charge hebdomadaire actuelle ;
    - charge mensuelle actuelle ;
    - nombre de nuits dans le mois ;
    - nombre de week-ends dans le mois ;
    - indisponibilités ;
    - chevauchements de créneaux.
    """
    if not _model_table_exists(Medecin):
        return []

    if not affectation or not affectation.id_jour or not affectation.id_jour.date:
        return []

    source_medecin = source_medecin or affectation.id_medecin
    source_specialite = ((getattr(source_medecin, "specialite", None) or "").strip()).lower()

    ai_model = load_model() if load_model is not None else None

    target_date = affectation.id_jour.date
    month_start = target_date.replace(day=1)
    month_end = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    week_start = target_date - dt.timedelta(days=target_date.weekday())
    week_end = week_start + dt.timedelta(days=7)

    target_start = affectation.heure_debut_effective
    target_end = affectation.heure_fin_effective
    is_target_night = bool(
        target_start in [dt.time(0, 0), dt.time(4, 0), dt.time(20, 0)]
        or (target_start and (target_start.hour < 8 or target_start.hour >= 20))
    )
    is_target_weekend = target_date.weekday() >= 5

    candidates = []

    medecins = Medecin.objects.all().order_by("nom", "prenom")

    for medecin in medecins:
        if source_medecin and medecin.id_medecin == source_medecin.id_medecin:
            continue

        if _medecin_has_overlapping_affectation(medecin, affectation):
            continue

        if _medecin_has_active_indisponibilite_for_date(
            medecin,
            target_date,
            excluded_indisponibilite_id=excluded_indisponibilite_id,
        ):
            continue

        specialite = ((getattr(medecin, "specialite", None) or "").strip()).lower()
        same_specialite = bool(source_specialite) and specialite == source_specialite

        # Compatibilité nuancée (0 à 100%) plutôt que le binaire "même
        # spécialité = 100%, sinon 65%" utilisé auparavant : une spécialité
        # proche (ex. Urgentiste sur un poste Réanimation) est maintenant
        # distinguée d'une spécialité réellement incompatible.
        poste_nom = affectation.id_poste.nom if affectation.id_poste else ""
        if compatibility_score_for_doctor is not None:
            try:
                compatibility_percent = round(
                    float(compatibility_score_for_doctor(specialite, poste_nom)) * 100
                )
            except Exception:
                compatibility_percent = 100 if same_specialite else 65
        else:
            compatibility_percent = 100 if same_specialite else 65

        # Score IA : fiabilité apprise sur l'historique réel (compatibilité +
        # stabilité passée) — un score élevé signifie faible risque, pas l'inverse.
        ai_score_percent = None
        if ai_model is not None and predict_score is not None and affectation.id_poste is not None:
            try:
                ai_score_percent = round(
                    float(predict_score(ai_model, medecin, affectation.id_poste, target_date)) * 100,
                    1,
                )
            except Exception:
                ai_score_percent = None

        week_qs = Affectation.objects.filter(
            id_medecin=medecin,
            id_jour__date__gte=week_start,
            id_jour__date__lt=week_end,
        )

        month_qs = (
            Affectation.objects
            .select_related("id_jour")
            .filter(
                id_medecin=medecin,
                id_jour__date__gte=month_start,
                id_jour__date__lt=month_end,
            )
        )

        week_affectations = week_qs.count()
        month_affectations = month_qs.count()

        # Dans ton planning, une affectation = un bloc de 4h.
        week_hours = week_affectations * 4
        month_hours = month_affectations * 4

        night_affectations = month_qs.filter(
            heure_debut_effective__in=[dt.time(0, 0), dt.time(4, 0), dt.time(20, 0)]
        ).count()

        weekend_affectations = 0
        for aff in month_qs:
            if aff.id_jour and aff.id_jour.date and aff.id_jour.date.weekday() >= 5:
                weekend_affectations += 1

        # (compatibility_percent déjà calculé plus haut via la matrice nuancée)

        # Score charge semaine : meilleur si le médecin est loin de 40h.
        # Si le remplacement ajoute 4h, on anticipe la charge après remplacement.
        projected_week_hours = week_hours + 4
        if projected_week_hours <= 40:
            weekly_score = max(0, round(100 - (projected_week_hours / 40) * 100))
        else:
            weekly_score = 0

        # Score charge mensuelle : meilleur si le médecin est proche mais pas au-dessus de 160h.
        projected_month_hours = month_hours + 4
        if projected_month_hours <= 160:
            monthly_score = max(0, round(100 - abs(160 - projected_month_hours) / 160 * 100))
        else:
            monthly_score = max(0, round(100 - ((projected_month_hours - 160) / 40) * 100))

        # Score nuits / week-ends : on favorise ceux qui en ont le moins.
        night_score = max(0, 100 - night_affectations * 12)
        weekend_score = max(0, 100 - weekend_affectations * 10)

        # Pondération finale.
        if ai_score_percent is not None:
            # La compatibilité et le risque appris se partagent le poids
            # auparavant entièrement dédié à la seule compatibilité binaire.
            score = round(
                (compatibility_percent * 0.20)
                + (ai_score_percent * 0.15)
                + (weekly_score * 0.25)
                + (monthly_score * 0.20)
                + (night_score * 0.10)
                + (weekend_score * 0.10)
            )
        else:
            score = round(
                (compatibility_percent * 0.35)
                + (weekly_score * 0.25)
                + (monthly_score * 0.20)
                + (night_score * 0.10)
                + (weekend_score * 0.10)
            )

        # Petite pénalité si le créneau à remplacer est une nuit et que le médecin a déjà beaucoup de nuits.
        if is_target_night and night_affectations >= 4:
            score -= 8

        # Petite pénalité si le créneau est un week-end et que le médecin a déjà beaucoup de week-ends.
        if is_target_weekend and weekend_affectations >= 4:
            score -= 8

        score = max(0, min(100, int(score)))

        # Raisons lisibles affichées par le template indisponibilite_replacements.html
        # (candidate.reasons) — absentes jusqu'ici, ce bloc du template
        # s'affichait donc vide malgré la présence du champ dans le HTML.
        reasons = []
        if compatibility_percent >= 95:
            reasons.append("Spécialité fortement compatible")
        elif compatibility_percent >= 75:
            reasons.append("Spécialité compatible")
        elif compatibility_percent > 0:
            reasons.append("Compatibilité partielle")
        if ai_score_percent is not None:
            reasons.append(f"Score IA de fiabilité (compatibilité + stabilité apprise) : {ai_score_percent}%")
        reasons.append(f"Charge semaine projetée : {projected_week_hours}h/40h")
        reasons.append(f"Mois en cours : {month_hours}h / {month_affectations} affectation(s)")

        candidates.append({
            "medecin": medecin,
            "same_specialite": same_specialite,

            # Champs principaux pour le template.
            "score": score,
            "score_percent": f"{score}%",
            "percent": score,
            "percentage": score,
            "pourcentage": score,
            "pourcentage_score": score,

            # Compatibilité métier.
            "compatibility_percent": compatibility_percent,
            "compatibilite_percent": compatibility_percent,
            "compatibilite_metier": compatibility_percent,
            "match_specialite": same_specialite,

            # Score IA de fiabilité (compatibilité + stabilité apprise ;
            # élevé = fiable/faible risque). None si modèle indisponible.
            "ai_score_percent": ai_score_percent,
            "score_ia": ai_score_percent,

            # Alias attendus par templates/scheduler/indisponibilite_replacements.html
            # (auparavant absents : ces champs s'affichaient vides malgré leur
            # présence dans le HTML du template).
            "workload_hours_week": week_hours,
            "total_month_affectations": month_affectations,
            "night_count_month": night_affectations,
            "weekend_count_month": weekend_affectations,
            "reasons": reasons,

            # Charge.
            "week_hours": week_hours,
            "weekly_hours": week_hours,
            "charge_semaine": week_hours,
            "projected_week_hours": projected_week_hours,
            "week_limit": 40,
            "max_week_hours": 40,

            # Mois.
            "month_affectations": month_affectations,
            "affectations_mois": month_affectations,
            "month_hours": month_hours,
            "heures_mois": month_hours,

            # Nuits / week-ends.
            "night_affectations": night_affectations,
            "nuits_mois": night_affectations,
            "weekend_affectations": weekend_affectations,
            "weekends_mois": weekend_affectations,

            # Détails utiles.
            "weekly_score": weekly_score,
            "monthly_score": monthly_score,
            "night_score": night_score,
            "weekend_score": weekend_score,
        })

    candidates.sort(
        key=lambda row: (
            -row["score"],
            row["projected_week_hours"],
            row["month_hours"],
            row["night_affectations"],
            row["weekend_affectations"],
            0 if row["same_specialite"] else 1,
            (row["medecin"].nom or "").lower(),
            (row["medecin"].prenom or "").lower(),
        )
    )

    return candidates


def _build_replacement_context_for_indisponibilite(indisponibilite):
    impacted_rows = []
    total_candidates = 0

    for affectation in _get_impacted_affectations_for_indisponibilite(indisponibilite):
        candidates = _get_available_replacement_candidates(
            affectation,
            source_medecin=indisponibilite.medecin,
            excluded_indisponibilite_id=indisponibilite.pk,
        )

        total_candidates += len(candidates)

        impacted_rows.append({
            "affectation": affectation,
            "candidates": candidates,
            "candidates_count": len(candidates),
        })

    return {
        "impacted_rows": impacted_rows,
        "impacted_count": len(impacted_rows),
        "total_candidates": total_candidates,
    }


def _ensure_next_month_generated_if_needed():
    # Sécurité : ne jamais lancer une génération lourde automatiquement au chargement des pages.
    # La génération doit être déclenchée manuellement via la vue generate_month_schedule_specialites.
    return

    if not _planning_tables_ready():
        return

    today = dt.date.today()
    if today.day < 15:
        return

    next_y, next_m = _next_month(today.year, today.month)
    start, end = _month_range(next_y, next_m)

    existing_days = set(
        Jour.objects.filter(date__gte=start, date__lt=end).values_list("date", flat=True)
    )

    current = start
    while current < end:
        if current not in existing_days:
            try:
                Jour.objects.create(date=current)
            except Exception:
                pass
        current += dt.timedelta(days=1)

    already_exists = Affectation.objects.filter(
        id_jour__date__gte=start,
        id_jour__date__lt=end,
    ).exists()

    if already_exists:
        return

    try:
        call_command("generate_month_schedule_v3", y=next_y, m=next_m)
        _create_planning_log(
            action="AUTO_GENERATE",
            description=f"Génération automatique du planning {next_m:02d}/{next_y} via generate_month_schedule_v3.",
            target_type="month",
            target_id=(next_y * 100 + next_m),
            after_data={"year": next_y, "month": next_m, "command": "generate_month_schedule_v3"},
        )
        _notify_all_admins(
            titre="Planning du mois suivant généré",
            message=f"Le planning {next_m:02d}/{next_y} a été généré automatiquement.",
            link=f"{reverse('calendar')}?y={next_y}&m={next_m}",
            type_notification="SYSTEM",
        )
        return
    except Exception:
        pass

    try:
        call_command("generate_month_schedule_specialites", y=next_y, m=next_m, replace="all")
        _create_planning_log(
            action="AUTO_GENERATE",
            description=f"Génération automatique du planning {next_m:02d}/{next_y} via generate_month_schedule_specialites.",
            target_type="month",
            target_id=(next_y * 100 + next_m),
            after_data={"year": next_y, "month": next_m, "command": "generate_month_schedule_specialites"},
        )
        _notify_all_admins(
            titre="Planning du mois suivant généré",
            message=f"Le planning {next_m:02d}/{next_y} a été généré automatiquement.",
            link=f"{reverse('calendar')}?y={next_y}&m={next_m}",
            type_notification="SYSTEM",
        )
    except Exception:
        pass


def _build_month_days(y: int, m: int, today: dt.date):
    cal = calendar.Calendar(firstweekday=0)
    month_days = []
    for day in cal.itermonthdates(y, m):
        css = "muted" if day.month != m else ""
        month_days.append({
            "day": day.day,
            "date": day.strftime("%Y-%m-%d"),
            "css": css,
            "is_today": (day == today),
        })
    return month_days


def _build_events_for_month(y: int, m: int, user):
    if not _planning_tables_ready():
        return []

    start, end = _month_range(y, m)

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(id_jour__date__gte=start, id_jour__date__lt=end)
    )

    qs = _filter_affectations_for_user(qs, user)
    qs = qs.order_by("id_jour__date", "heure_debut_effective", "id_medecin__nom", "id_medecin__prenom")

    events = []
    for affectation in qs:
        med = affectation.id_medecin
        poste = affectation.id_poste
        jour = affectation.id_jour

        statut = (affectation.statut or "AUTO").upper()

        status_class_map = {
            "VALIDE": "status-valide",
            "PROPOSE": "status-propose",
            "AUTO": "status-auto",
            "MODIFIE": "status-modifie",
            "A_REPLANIFIER": "status-replanifier",
            "ANNULE": "status-annule",
        }

        events.append({
            "id_affectation": affectation.id_affectation,
            "date": jour.date.strftime("%Y-%m-%d") if jour and jour.date else "",
            "poste": _safe_text(poste.nom if poste else ""),
            "specialite": _safe_text(med.specialite if med else ""),
            "medecin_id": med.id_medecin if med else "",
            "medecin_nom": _safe_text(med.nom if med else ""),
            "medecin_prenom": _safe_text(med.prenom if med else ""),
            "heure_debut_effective": affectation.heure_debut_effective.strftime(
                "%H:%M") if affectation.heure_debut_effective else "",
            "heure_fin_effective": affectation.heure_fin_effective.strftime(
                "%H:%M") if affectation.heure_fin_effective else "",
            "statut": statut,
            "status_class": status_class_map.get(statut, "status-default"),
        })

    return events


def _build_dashboard_charts(qs, y: int, m: int):
    status_raw = [
        ("Validées", qs.filter(statut__iexact="VALIDE").count()),
        ("Auto", qs.filter(statut__iexact="AUTO").count()),
        ("Proposées", qs.filter(statut__iexact="PROPOSE").count()),
        ("Annulées", qs.filter(statut__iexact="ANNULE").count()),
        ("À replanifier", qs.filter(statut__iexact="A_REPLANIFIER").count()),
    ]
    status_total = sum(v for _, v in status_raw) or 1
    status_chart = [
        {"label": label, "value": value, "percent": round((value / status_total) * 100, 1)}
        for label, value in status_raw
    ]

    postes_map = {}
    for affectation in qs:
        poste_nom = _safe_text(affectation.id_poste.nom if affectation.id_poste else "Sans poste")
        postes_map[poste_nom] = postes_map.get(poste_nom, 0) + 1

    postes_items = sorted(postes_map.items(), key=lambda x: (-x[1], x[0]))[:8]
    postes_max = max([v for _, v in postes_items], default=1)
    postes_chart = [
        {"label": label, "value": value, "percent": round((value / postes_max) * 100, 1)}
        for label, value in postes_items
    ]

    med_map = {}
    for affectation in qs:
        med = affectation.id_medecin
        if med:
            label = _safe_text(f"{med.nom} {med.prenom}".strip())
            med_map[label] = med_map.get(label, 0) + 1

    med_items = sorted(med_map.items(), key=lambda x: (-x[1], x[0]))[:8]
    med_max = max([v for _, v in med_items], default=1)
    top_medecins_chart = [
        {"label": label, "value": value, "percent": round((value / med_max) * 100, 1)}
        for label, value in med_items
    ]

    nb_days_in_month = calendar.monthrange(y, m)[1]
    daily_map = {day: 0 for day in range(1, nb_days_in_month + 1)}
    for affectation in qs:
        if affectation.id_jour and affectation.id_jour.date and affectation.id_jour.date.month == m and affectation.id_jour.date.year == y:
            daily_map[affectation.id_jour.date.day] += 1

    daily_max = max(daily_map.values(), default=1) or 1
    daily_load_chart = [
        {"day": day, "value": value, "height": max(6, round((value / daily_max) * 100)) if value > 0 else 6}
        for day, value in sorted(daily_map.items(), key=lambda x: x[0])
    ]

    return {
        "status_chart": status_chart,
        "postes_chart": postes_chart,
        "top_medecins_chart": top_medecins_chart,
        "daily_load_chart": daily_load_chart,
    }


def _build_pdf_affectations_rows(user, y: int, m: int):
    if not _planning_tables_ready():
        return []

    start, end = _month_range(y, m)
    qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(id_jour__date__gte=start, id_jour__date__lt=end)
    )
    qs = _filter_affectations_for_user(qs, user)
    qs = qs.order_by("id_jour__date", "heure_debut_effective", "id_medecin__nom", "id_medecin__prenom")

    rows = []
    for affectation in qs:
        rows.append([
            affectation.id_jour.date.strftime("%d/%m/%Y") if affectation.id_jour and affectation.id_jour.date else "",
            _safe_text(f"Dr {affectation.id_medecin.nom} {affectation.id_medecin.prenom}".strip()) if affectation.id_medecin else "",
            _safe_text(affectation.id_medecin.specialite if affectation.id_medecin and affectation.id_medecin.specialite else ""),
            _safe_text(affectation.id_poste.nom if affectation.id_poste else ""),
            affectation.heure_debut_effective.strftime("%H:%M") if affectation.heure_debut_effective else "",
            affectation.heure_fin_effective.strftime("%H:%M") if affectation.heure_fin_effective else "",
            affectation.statut or "AUTO",
        ])
    return rows


@login_required
def intranet_inbox_view(request):
    if _model_table_exists(Notification):
        rows = Notification.objects.filter(recipient_user=request.user).order_by("-created_at")[:50]
    else:
        rows = []
    return render(
        request,
        "scheduler/notifications_list.html",
        {
            "rows": rows,
            "is_manager": _is_manager(request.user),
        },
    )


@login_required
def calendar_view(request):
    # Génération automatique désactivée pour éviter le blocage de la page.
    # _ensure_next_month_generated_if_needed()

    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))

    month_label = _month_label(y, m)
    month_days = _build_month_days(y, m, today)
    events = _build_events_for_month(y, m, request.user)
    identity_labels = _get_user_identity_labels(request.user)

    context = {
        "y": y,
        "m": m,
        "month_label": month_label,
        "month_days_json": json.dumps(month_days, ensure_ascii=False),
        "events_json": json.dumps(events, ensure_ascii=False),
        "is_manager": _is_manager(request.user),
        "welcome_message": identity_labels["welcome_message"],
        "user_role_label": identity_labels["user_role_label"],
        "planning_data_missing": not _planning_tables_ready(),
        "notifications_count": Notification.objects.filter(
            recipient_user=request.user,
            is_read=False,
            type_notification="INDISPO",
        ).count() if _model_table_exists(Notification) else 0,
    }
    return render(request, "scheduler/calendar.html", context)




@login_required
def calendar_classic_view(request):
    # Génération automatique désactivée pour éviter le blocage de la page.
    # _ensure_next_month_generated_if_needed()

    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))

    month_label = _month_label(y, m)
    month_days = _build_month_days(y, m, today)
    events = _build_events_for_month(y, m, request.user)
    identity_labels = _get_user_identity_labels(request.user)

    context = {
        "y": y,
        "m": m,
        "month_label": month_label,
        "month_days_json": json.dumps(month_days, ensure_ascii=False),
        "events_json": json.dumps(events, ensure_ascii=False),
        "is_manager": _is_manager(request.user),
        "welcome_message": identity_labels["welcome_message"],
        "user_role_label": identity_labels["user_role_label"],
        "planning_data_missing": not _planning_tables_ready(),
        "notifications_count": Notification.objects.filter(
            recipient_user=request.user,
            is_read=False,
            type_notification="INDISPO",
        ).count() if _model_table_exists(Notification) else 0,
    }
    return render(request, "scheduler/calendar_classic.html", context)


@login_required
def parametres_view(request):
    notifications_count = (
        _filter_notifications_for_user(Notification.objects.filter(is_read=False), request.user).count()
        if _model_table_exists(Notification) else 0
    )

    return render(
        request,
        "scheduler/settings.html",
        {
            "is_manager": _is_manager(request.user),
            "indisponibilites_count": Indisponibilite.objects.filter(is_active=True).count()
            if _is_manager(request.user) and _model_table_exists(Indisponibilite) else 0,
            "logs_count": _filter_logs_for_user(PlanningLog.objects.all(), request.user).count()
            if _model_table_exists(PlanningLog) else 0,
            "notifications_count": notifications_count,
        },
    )


@login_required
def dashboard_view(request):
    # Génération automatique désactivée pour éviter le blocage de la page.
    # _ensure_next_month_generated_if_needed()

    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))

    start, end = _month_range(y, m)
    month_label = _month_label(y, m)

    if not _planning_tables_ready():
        context = {
            "y": y,
            "m": m,
            "month_label": month_label,
            "is_manager": _is_manager(request.user),
            "total_affectations": 0,
            "total_medecins": 0,
            "total_postes": 0,
            "nb_jours_sans_affectations": 0,
            "jours_sans_affectations": [],
            "affectations_validees": 0,
            "affectations_auto": 0,
            "affectations_proposees": 0,
            "affectations_annulees": 0,
            "top_medecins": [],
            "status_chart": [],
            "postes_chart": [],
            "top_medecins_chart": [],
            "daily_load_chart": [],
            "planning_data_missing": True,
        }
        return render(request, "scheduler/dashboard.html", context)

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(id_jour__date__gte=start, id_jour__date__lt=end)
    )
    qs = _filter_affectations_for_user(qs, request.user)

    total_affectations = qs.count()
    total_medecins = qs.values("id_medecin_id").distinct().count()
    total_postes = qs.values("id_poste_id").distinct().count()

    jours_avec_affectations = set(qs.values_list("id_jour__date", flat=True).distinct())
    nb_days_in_month = calendar.monthrange(y, m)[1]
    all_days = [dt.date(y, m, d) for d in range(1, nb_days_in_month + 1)]
    jours_sans_affectations = [d for d in all_days if d not in jours_avec_affectations]
    nb_jours_sans_affectations = len(jours_sans_affectations)

    affectations_validees = qs.filter(statut__iexact="VALIDE").count()
    affectations_auto = qs.filter(statut__iexact="AUTO").count()
    affectations_proposees = qs.filter(statut__iexact="PROPOSE").count()
    affectations_annulees = qs.filter(statut__iexact="ANNULE").count()

    med_counts = {}
    for affectation in qs:
        med = affectation.id_medecin
        if med:
            key = med.id_medecin
            if key not in med_counts:
                med_counts[key] = {"nom": _safe_text(f"{med.nom} {med.prenom}".strip()), "n": 0}
            med_counts[key]["n"] += 1

    top_medecins = sorted(med_counts.values(), key=lambda x: (-x["n"], x["nom"]))[:8]
    charts = _build_dashboard_charts(qs, y, m)

    context = {
        "y": y,
        "m": m,
        "month_label": month_label,
        "is_manager": _is_manager(request.user),
        "total_affectations": total_affectations,
        "total_medecins": total_medecins,
        "total_postes": total_postes,
        "nb_jours_sans_affectations": nb_jours_sans_affectations,
        "jours_sans_affectations": jours_sans_affectations[:10],
        "affectations_validees": affectations_validees,
        "affectations_auto": affectations_auto,
        "affectations_proposees": affectations_proposees,
        "affectations_annulees": affectations_annulees,
        "top_medecins": top_medecins,
        "status_chart": charts["status_chart"],
        "postes_chart": charts["postes_chart"],
        "top_medecins_chart": charts["top_medecins_chart"],
        "daily_load_chart": charts["daily_load_chart"],
        "planning_data_missing": False,
    }
    return render(request, "scheduler/dashboard.html", context)


@login_required
def rapports_view(request):
    if not _is_manager(request.user):
        return render(request, "scheduler/rapports.html", {"logs": [], "is_manager": False})

    logs = PlanningLog.objects.all().order_by("-id")[:50] if _model_table_exists(PlanningLog) else []
    return render(request, "scheduler/rapports.html", {"logs": logs, "is_manager": True})


@login_required
def history_view(request):
    rows = PlanningLog.objects.select_related("actor_user", "medecin").all() if _model_table_exists(PlanningLog) else []
    if rows != []:
        rows = _filter_logs_for_user(rows, request.user)

    return render(request, "scheduler/history.html", {"rows": rows, "is_manager": _is_manager(request.user)})


@login_required
def notifications_list_view(request):
    rows = Notification.objects.select_related("recipient_user", "medecin").all() if _model_table_exists(Notification) else []
    if rows != []:
        rows = _filter_notifications_for_user(rows, request.user)

    show_all = request.GET.get("all") == "1"
    if not show_all and rows != []:
        rows = rows.filter(is_read=False)

    return render(
        request,
        "scheduler/notifications_list.html",
        {"rows": rows, "is_manager": _is_manager(request.user), "show_all": show_all},
    )


@login_required
def notification_mark_read_view(request, pk: int):
    notif = get_object_or_404(Notification, pk=pk, recipient_user=request.user)
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = timezone.now()
        notif.save(update_fields=["is_read", "read_at"])

    next_url = request.GET.get("next") or reverse("notifications_list")
    return redirect(next_url)


@login_required
def notifications_mark_all_read_view(request):
    qs = Notification.objects.filter(recipient_user=request.user, is_read=False)
    qs.update(is_read=True, read_at=timezone.now())
    return redirect(reverse("notifications_list"))


@login_required
def indisponibilites_list_view(request):
    items = _get_indisponibilites_for_user(request.user) if _model_table_exists(Indisponibilite) else []
    return render(
        request,
        "scheduler/indisponibilites_list.html",
        {"items": items, "is_manager": _is_manager(request.user)},
    )


@login_required
def indisponibilite_create_view(request):
    medecin_connected = _get_user_medecin(request.user)

    if not _is_manager(request.user) and medecin_connected is None:
        return HttpResponseForbidden("Aucun profil médecin lié à ce compte.")

    if request.method == "POST":
        form = IndisponibiliteForm(request.POST, current_user=request.user)
        if form.is_valid():
            item = form.save(commit=False)

            if not _is_manager(request.user):
                item.medecin = medecin_connected

            if hasattr(item, "is_active"):
                item.is_active = True

            item.save()

            impacted = _mark_impacted_affectations_for_replanning(
                medecin=item.medecin,
                date_debut=item.date_debut,
                date_fin=item.date_fin,
            )

            _create_planning_log(
                action="INDISPO_CREATE",
                description=(
                    f"Création d'une indisponibilité pour Dr {item.medecin.nom} {item.medecin.prenom} "
                    f"du {item.date_debut} au {item.date_fin}. "
                    f"{impacted} créneau(x) marqué(s) A_REPLANIFIER."
                ),
                actor_user=request.user,
                medecin=item.medecin,
                target_type="Indisponibilite",
                target_id=item.pk,
                after_data=_serialize_indisponibilite(item),
            )

            _notify_medecin_account(
                medecin=item.medecin,
                titre="Indisponibilité enregistrée",
                message=f"Votre indisponibilité a été enregistrée du {item.date_debut} au {item.date_fin}.",
                link=reverse("indisponibilites_list"),
                type_notification="INDISPO",
            )

            _notify_all_admins(
                titre="Nouvelle indisponibilité à traiter",
                message=(
                    f"Dr {item.medecin.nom} {item.medecin.prenom} a déclaré une indisponibilité "
                    f"du {item.date_debut} au {item.date_fin}. "
                    f"Motif : {getattr(item, 'raison', '') or getattr(item, 'commentaire', '') or '—'}."
                ),
                link=reverse("indisponibilites_list"),
                medecin=item.medecin,
                type_notification="INDISPO",
            )

            messages.success(
                request,
                f"Indisponibilité enregistrée avec succès. {impacted} créneau(x) impacté(s) marqué(s) à replanifier."
            )
            return redirect("indisponibilites_list")
    else:
        form = IndisponibiliteForm(current_user=request.user)
    return render(
        request,
        "scheduler/indisponibilite_form.html",
        {
            "form": form,
            "page_title": "Déclarer une indisponibilité",
            "submit_label": "Envoyer la demande",
            "is_manager": _is_manager(request.user),
        },
    )


@login_required
def indisponibilite_update_view(request, pk: int):
    item = get_object_or_404(Indisponibilite, pk=pk)

    if not _is_manager(request.user):
        medecin_connected = _get_user_medecin(request.user)
        if medecin_connected is None or item.medecin_id != medecin_connected.id_medecin:
            return HttpResponseForbidden("Accès refusé.")

    before_data = _serialize_indisponibilite(item)

    if request.method == "POST":
        form = IndisponibiliteForm(request.POST, instance=item, current_user=request.user)
        if form.is_valid():
            item = form.save(commit=False)

            if not _is_manager(request.user):
                item.medecin = _get_user_medecin(request.user)

            if hasattr(item, "is_active") and item.is_active is None:
                item.is_active = True

            item.save()

            impacted = _mark_impacted_affectations_for_replanning(
                medecin=item.medecin,
                date_debut=item.date_debut,
                date_fin=item.date_fin,
            )

            _create_planning_log(
                action="INDISPO_UPDATE",
                description=(
                    f"Modification d'une indisponibilité pour Dr {item.medecin.nom} {item.medecin.prenom} "
                    f"du {item.date_debut} au {item.date_fin}. "
                    f"{impacted} créneau(x) marqué(s) A_REPLANIFIER."
                ),
                actor_user=request.user,
                medecin=item.medecin,
                target_type="Indisponibilite",
                target_id=item.pk,
                before_data=before_data,
                after_data=_serialize_indisponibilite(item),
            )

            _notify_medecin_account(
                medecin=item.medecin,
                titre="Indisponibilité mise à jour",
                message=f"Votre indisponibilité a été mise à jour : du {item.date_debut} au {item.date_fin}.",
                link=reverse("indisponibilites_list"),
                type_notification="INDISPO",
            )

            _notify_all_admins(
                titre="Indisponibilité mise à jour",
                message=(
                    f"L'indisponibilité de Dr {item.medecin.nom} {item.medecin.prenom} "
                    f"a été mise à jour pour la période {item.date_debut} → {item.date_fin}."
                ),
                link=reverse("indisponibilites_list"),
                medecin=item.medecin,
                type_notification="INDISPO",
            )

            messages.success(
                request,
                f"Indisponibilité modifiée avec succès. {impacted} créneau(x) impacté(s) marqué(s) à replanifier."
            )
            return redirect("indisponibilites_list")
    else:
        form = IndisponibiliteForm(instance=item, current_user=request.user)

    return render(
        request,
        "scheduler/indisponibilite_form.html",
        {
            "form": form,
            "page_title": "Modifier une indisponibilité",
            "submit_label": "Mettre à jour",
            "is_manager": _is_manager(request.user),
        },
    )


@login_required
def indisponibilite_delete_view(request, pk: int):
    item = get_object_or_404(Indisponibilite, pk=pk)

    if not _is_manager(request.user):
        medecin_connected = _get_user_medecin(request.user)
        if medecin_connected is None or item.medecin_id != medecin_connected.id_medecin:
            return HttpResponseForbidden("Accès refusé.")

    before_data = _serialize_indisponibilite(item)

    if request.method == "POST":
        medecin = item.medecin
        target_id = item.pk
        item.delete()

        _create_planning_log(
            action="INDISPO_DELETE",
            description=f"Suppression d'une indisponibilité pour Dr {medecin.nom} {medecin.prenom}.",
            actor_user=request.user,
            medecin=medecin,
            target_type="Indisponibilite",
            target_id=target_id,
            before_data=before_data,
            after_data=None,
        )

        _notify_medecin_account(
            medecin=medecin,
            titre="Indisponibilité supprimée",
            message="Une indisponibilité liée à votre planning a été supprimée.",
            link=reverse("indisponibilites_list"),
            type_notification="INDISPO",
        )

        _notify_all_admins(
            titre="Indisponibilité supprimée",
            message=f"L'indisponibilité de Dr {medecin.nom} {medecin.prenom} a été supprimée.",
            link=reverse("indisponibilites_list"),
            medecin=medecin,
            type_notification="INDISPO",
        )

        messages.success(request, "Indisponibilité supprimée avec succès.")
        return redirect("indisponibilites_list")

    return render(
        request,
        "scheduler/indisponibilite_confirm_delete.html",
        {
            "item": item,
            "is_manager": _is_manager(request.user),
        },
    )


@login_required
def indisponibilite_accept_view(request, pk: int):
    denied = _require_manager(request)
    if denied:
        return denied

    item = get_object_or_404(Indisponibilite, pk=pk)

    if hasattr(item, "is_active"):
        item.is_active = True
        item.save(update_fields=["is_active"])
    else:
        item.save()

    impacted = _mark_impacted_affectations_for_replanning(
        medecin=item.medecin,
        date_debut=item.date_debut,
        date_fin=item.date_fin,
    )
    replacement_context = _build_replacement_context_for_indisponibilite(item)

    _create_planning_log(
        action="INDISPO_ACCEPT",
        description=(
            f"Acceptation de l'indisponibilité pour Dr {item.medecin.nom} {item.medecin.prenom}. "
            f"{impacted} créneau(x) impacté(s)."
        ),
        actor_user=request.user,
        medecin=item.medecin,
        target_type="Indisponibilite",
        target_id=item.pk,
        after_data={
            **_serialize_indisponibilite(item),
            "impacted_count": replacement_context["impacted_count"],
        },
    )

    _notify_medecin_account(
        medecin=item.medecin,
        titre="Indisponibilité acceptée",
        message=(
            f"Votre indisponibilité du {item.date_debut} au {item.date_fin} a été acceptée par l'administration. "
            f"{replacement_context['impacted_count']} créneau(x) de planning sont concernés."
        ),
        link=reverse("indisponibilites_list"),
        type_notification="INDISPO",
    )

    if replacement_context["impacted_count"] > 0:
        messages.success(
            request,
            f"Indisponibilité acceptée. {replacement_context['impacted_count']} créneau(x) impacté(s) : choisissez maintenant les remplaçants disponibles."
        )
        return redirect("indisponibilite_replacements", pk=item.pk)

    messages.success(request, "Indisponibilité acceptée. Aucun créneau de planning n'est impacté.")
    return redirect("indisponibilites_list")


@login_required
def indisponibilite_refuse_view(request, pk: int):
    denied = _require_manager(request)
    if denied:
        return denied

    item = get_object_or_404(Indisponibilite, pk=pk)

    if request.method == "POST":
        form = IndisponibiliteRefusForm(request.POST)
        if form.is_valid():
            motif_refus = form.cleaned_data["motif_refus"]

            commentaire_existant = (getattr(item, "commentaire", "") or "").strip()
            commentaire_refus = f"[REFUS ADMIN] {motif_refus}"

            if commentaire_existant:
                item.commentaire = f"{commentaire_existant}\n\n{commentaire_refus}"
            else:
                item.commentaire = commentaire_refus

            if hasattr(item, "is_active"):
                item.is_active = False

            fields_to_update = ["commentaire"]
            if hasattr(item, "is_active"):
                fields_to_update.append("is_active")

            item.save(update_fields=fields_to_update)

            _create_planning_log(
                action="INDISPO_REFUSE",
                description=f"Refus de l'indisponibilité pour Dr {item.medecin.nom} {item.medecin.prenom}. Motif : {motif_refus}",
                actor_user=request.user,
                medecin=item.medecin,
                target_type="Indisponibilite",
                target_id=item.pk,
                after_data=_serialize_indisponibilite(item),
            )

            _notify_medecin_account(
                medecin=item.medecin,
                titre="Indisponibilité refusée",
                message=(
                    f"Votre indisponibilité du {item.date_debut} au {item.date_fin} a été refusée. "
                    f"Motif : {motif_refus}"
                ),
                link=reverse("indisponibilites_list"),
                type_notification="INDISPO",
            )

            messages.success(request, "Indisponibilité refusée.")
            return redirect("indisponibilites_list")
    else:
        form = IndisponibiliteRefusForm()

    return render(
        request,
        "scheduler/indisponibilite_refuse.html",
        {
            "item": item,
            "form": form,
            "is_manager": True,
        },
    )


@login_required
def affectation_set_status(request, id_affectation: int):
    denied = _require_manager(request)
    if denied:
        return denied

    affectation = get_object_or_404(Affectation, pk=id_affectation)
    before = _serialize_affectation(affectation)

    if request.method == "POST":
        new_status = (request.POST.get("statut") or "").strip().upper()
        if new_status:
            affectation.statut = new_status
            affectation.save(update_fields=["statut"])

            _create_planning_log(
                action="AFFECTATION_STATUS",
                description=f"Changement du statut de l'affectation #{affectation.id_affectation} vers {new_status}.",
                actor_user=request.user,
                medecin=affectation.id_medecin,
                target_type="Affectation",
                target_id=affectation.id_affectation,
                before_data=before,
                after_data=_serialize_affectation(affectation),
            )

            _notify_medecin_account(
                medecin=affectation.id_medecin,
                titre="Statut d'affectation mis à jour",
                message=f"Le statut de votre créneau du {affectation.id_jour.date if affectation.id_jour else '—'} a été mis à jour : {new_status}.",
                link=reverse("calendar"),
                type_notification="PLANNING_CHANGE",
            )

            messages.success(request, "Statut mis à jour.")

    next_url = request.GET.get("next") or reverse("calendar")
    return redirect(next_url)


@login_required
def indisponibilite_replacements_view(request, pk: int):
    denied = _require_manager(request)
    if denied:
        return denied

    item = get_object_or_404(Indisponibilite.objects.select_related("medecin"), pk=pk)
    context = _build_replacement_context_for_indisponibilite(item)

    return render(
        request,
        "scheduler/indisponibilite_replacements.html",
        {
            "item": item,
            "impacted_rows": context["impacted_rows"],
            "impacted_count": context["impacted_count"],
            "total_candidates": context["total_candidates"],
            "is_manager": True,
        },
    )


@login_required
def affectation_replace_medecin_view(request, id_affectation: int):
    denied = _require_manager(request)
    if denied:
        return denied

    affectation = get_object_or_404(
        Affectation.objects.select_related("id_jour", "id_poste", "id_medecin"),
        pk=id_affectation,
    )

    next_url = request.GET.get("next") or reverse("calendar")

    if request.method != "POST":
        return redirect(next_url)

    replacement_id = request.POST.get("replacement_medecin_id")
    if not replacement_id:
        messages.error(request, "Aucun médecin remplaçant sélectionné.")
        return redirect(next_url)

    replacement = get_object_or_404(Medecin, pk=replacement_id)
    original_medecin = affectation.id_medecin

    if replacement.id_medecin == original_medecin.id_medecin:
        messages.error(request, "Le médecin sélectionné est déjà affecté à ce créneau.")
        return redirect(next_url)

    if _medecin_has_overlapping_affectation(replacement, affectation):
        messages.error(request, "Ce médecin a déjà une affectation sur ce même créneau.")
        return redirect(next_url)

    if _medecin_has_active_indisponibilite_for_date(replacement, affectation.id_jour.date):
        messages.error(request, "Ce médecin est indisponible sur la période demandée.")
        return redirect(next_url)

    before_data = _serialize_affectation(affectation)
    affectation.id_medecin = replacement
    affectation.statut = "MODIFIE"
    affectation.save(update_fields=["id_medecin", "statut"])

    _create_planning_log(
        action="AFFECTATION_STATUS",
        description=(
            f"Remplacement sur l'affectation #{affectation.id_affectation} : "
            f"Dr {original_medecin.nom} {original_medecin.prenom} remplacé par "
            f"Dr {replacement.nom} {replacement.prenom}."
        ),
        actor_user=request.user,
        medecin=replacement,
        target_type="Affectation",
        target_id=affectation.id_affectation,
        before_data=before_data,
        after_data=_serialize_affectation(affectation),
    )

    _notify_medecin_account(
        medecin=replacement,
        titre="Nouveau remplacement assigné",
        message=(
            f"Vous avez été affecté en remplacement sur le créneau du {affectation.id_jour.date} "
            f"({affectation.id_poste.nom if affectation.id_poste else 'Poste'}) "
            f"de {affectation.heure_debut_effective.strftime('%H:%M') if affectation.heure_debut_effective else '—'} "
            f"à {affectation.heure_fin_effective.strftime('%H:%M') if affectation.heure_fin_effective else '—'}."
        ),
        link=reverse("calendar"),
        type_notification="PLANNING_CHANGE",
    )

    _notify_medecin_account(
        medecin=original_medecin,
        titre="Créneau replanifié",
        message=(
            f"Votre créneau du {affectation.id_jour.date} "
            f"({affectation.id_poste.nom if affectation.id_poste else 'Poste'}) a été replanifié par l'administration."
        ),
        link=reverse("calendar"),
        type_notification="PLANNING_CHANGE",
    )

    messages.success(
        request,
        f"Remplacement effectué : Dr {replacement.nom} {replacement.prenom} a été affecté à ce créneau."
    )
    return redirect(next_url)


@login_required
def export_affectations_csv(request):
    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))

    start, end = _month_range(y, m)

    if not _planning_tables_ready():
        return HttpResponse("Aucune donnée de planning disponible.", content_type="text/plain; charset=utf-8")

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_medecin", "id_poste")
        .filter(id_jour__date__gte=start, id_jour__date__lt=end)
    )
    qs = _filter_affectations_for_user(qs, request.user)
    qs = qs.order_by("id_jour__date", "heure_debut_effective", "id_medecin__nom", "id_medecin__prenom")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="planning_{y}_{m:02d}.csv"'

    writer = csv.writer(response, delimiter=";")
    writer.writerow(["Date", "Médecin", "Spécialité", "Poste", "Début", "Fin", "Statut"])

    for affectation in qs:
        writer.writerow([
            affectation.id_jour.date.strftime("%d/%m/%Y") if affectation.id_jour and affectation.id_jour.date else "",
            _safe_text(f"Dr {affectation.id_medecin.nom} {affectation.id_medecin.prenom}".strip()) if affectation.id_medecin else "",
            _safe_text(affectation.id_medecin.specialite if affectation.id_medecin and affectation.id_medecin.specialite else ""),
            _safe_text(affectation.id_poste.nom if affectation.id_poste else ""),
            affectation.heure_debut_effective.strftime("%H:%M") if affectation.heure_debut_effective else "",
            affectation.heure_fin_effective.strftime("%H:%M") if affectation.heure_fin_effective else "",
            affectation.statut or "AUTO",
        ])

    return response


@login_required
def export_planning_pdf(request):
    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))
    rows = _build_pdf_affectations_rows(request.user, y, m)

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=12 * mm,
        bottomMargin=10 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = styles["Title"]
    title_style.textColor = colors.HexColor("#1f3a5f")
    title_style.fontName = "Helvetica-Bold"

    meta_style = styles["Normal"]
    meta_style.fontName = "Helvetica"
    meta_style.fontSize = 9
    meta_style.textColor = colors.HexColor("#4b5d73")

    elements = []
    elements.append(Paragraph(f"Planning - {_month_label(y, m)}", title_style))
    elements.append(Spacer(1, 4 * mm))

    if _is_manager(request.user):
        elements.append(Paragraph("Vue : Administration", meta_style))
    else:
        medecin = _get_user_medecin(request.user)
        elements.append(
            Paragraph(_safe_text(f"Vue : Dr {medecin.nom} {medecin.prenom}") if medecin else "Vue : Médecin", meta_style)
        )

    elements.append(Paragraph(f"Généré le : {timezone.localtime().strftime('%d/%m/%Y %H:%M')}", meta_style))
    elements.append(Spacer(1, 8 * mm))

    table_data = [["Date", "Médecin", "Spécialité", "Poste", "Début", "Fin", "Statut"]]
    table_data.extend(rows if rows else [["—", "Aucune affectation", "", "", "", "", ""]])

    table = Table(
        table_data,
        colWidths=[30 * mm, 55 * mm, 40 * mm, 55 * mm, 18 * mm, 18 * mm, 25 * mm],
        repeatRows=1,
    )

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f5d8c")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 10),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor("#1f2d3d")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#f4f7fb"), colors.HexColor("#ffffff")]),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cfd8e3")),
        ("ALIGN", (4, 1), (6, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))

    elements.append(table)
    elements.append(Spacer(1, 10 * mm))
    elements.append(Paragraph("Document généré automatiquement - Planning Médical", meta_style))

    doc.build(elements)

    pdf = buffer.getvalue()
    buffer.close()

    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="planning_{y}_{m:02d}.pdf"'
    return response


@login_required
def admin_metier_home_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    stats = {
        "medecins_count": Medecin.objects.count() if _model_table_exists(Medecin) else 0,
        "indisponibilites_count": Indisponibilite.objects.filter(is_active=True).count() if _model_table_exists(Indisponibilite) else 0,
        "affectations_count": Affectation.objects.count() if _model_table_exists(Affectation) else 0,
        "notifications_count": (
            _filter_notifications_for_user(Notification.objects.filter(is_read=False), request.user).count()
            if _model_table_exists(Notification) else 0
        ),
    }
    return render(request, "scheduler/admin_metier_home.html", {"stats": stats, "is_manager": True})


@login_required
def admin_medecins_list_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    q = (request.GET.get("q") or "").strip()
    items = Medecin.objects.all().order_by("nom", "prenom") if _model_table_exists(Medecin) else []
    if q and items != []:
        items = items.filter(
            Q(nom__icontains=q) |
            Q(prenom__icontains=q) |
            Q(specialite__icontains=q)
        )

    return render(
        request,
        "scheduler/admin_medecins_list.html",
        {
            "items": items,
            "q": q,
            "is_manager": True,
        },
    )



@login_required
def ai_recommendations_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    if not _planning_tables_ready():
        return render(request, "scheduler/ai_recommendations.html", {
            "rows": [],
            "target_date": None,
            "month_label": "",
            "is_manager": _is_manager(request.user),
            "welcome_message": _get_user_identity_labels(request.user).get("welcome_message", ""),
            "user_role_label": _get_user_identity_labels(request.user).get("user_role_label", ""),
            "ai_enabled": False,
            "error_message": "Les tables nécessaires au planning ne sont pas prêtes.",
            "y": timezone.localdate().year,
            "m": timezone.localdate().month,
            "day": timezone.localdate().day,
        })

    today = timezone.localdate()

    try:
        y = int(request.GET.get("y", today.year))
        m = int(request.GET.get("m", today.month))
        day = int(request.GET.get("day", today.day))
        target_date = dt.date(y, m, day)
    except Exception:
        target_date = today
        y, m = target_date.year, target_date.month

    postes = list(
        Poste.objects
        .filter(heure_debut__isnull=False, heure_fin__isnull=False)
        .order_by("nom")
    )
    medecins = list(Medecin.objects.all().order_by("nom", "prenom"))

    existing_affectations = list(
        Affectation.objects
        .select_related("id_medecin", "id_poste", "id_jour")
        .filter(id_jour__date=target_date)
    )

    model = load_model() if load_model is not None else None
    ai_enabled = model is not None

    def _predict_safe(med, poste, day_date):
        if model is None or predict_score is None:
            return 0.0
        try:
            return float(predict_score(model, med, poste, day_date))
        except Exception:
            return 0.0

    def _has_overlap_same_day(medecin, poste):
        for aff in existing_affectations:
            if aff.id_medecin_id != medecin.id_medecin:
                continue

            if _times_overlap(
                aff.heure_debut_effective,
                aff.heure_fin_effective,
                poste.heure_debut,
                poste.heure_fin,
            ):
                return True
        return False

    def _norm_local(value):
        return _safe_text(value).strip().lower()

    def _required_specialites_local(poste_nom):
        poste_nom = _norm_local(poste_nom)
        rules = {
            "urgences jour": ("Réanimateur", "Traumatologue", "Cardiologue"),
            "urgences nuit": ("Réanimateur", "Traumatologue", "Infectiologue"),
            "soins intensifs": ("Anesthésiste-réanimateur", "Réanimateur"),
            "pédiatrie": ("Pédiatre",),
            "bloc opératoire": ("Chirurgien viscéral", "Chirurgien orthopédique", "Anesthésiste-réanimateur"),
        }
        for key, specs in rules.items():
            if key in poste_nom:
                return specs
        return tuple()

    rows = []

    for poste in postes:
        current_count = sum(
            1 for aff in existing_affectations
            if aff.id_poste_id == poste.id_poste
        )
        min_personnel = int(poste.min_personnel or 0)
        missing_count = max(0, min_personnel - current_count)
        proposed_affectations = [
            aff for aff in existing_affectations
            if aff.id_poste_id == poste.id_poste and (aff.statut or "").upper() == "PROPOSE"
        ]

        req_specs_human = _required_specialites_local(poste.nom or "")
        req_specs_norm = tuple(_norm_local(s) for s in req_specs_human if _norm_local(s))

        candidates = []

        for med in medecins:
            if _medecin_has_active_indisponibilite_for_date(med, target_date):
                continue

            if _has_overlap_same_day(med, poste):
                continue

            score = _predict_safe(med, poste, target_date)
            med_spec_norm = _norm_local(getattr(med, "specialite", "") or "")
            match_specialite = bool(req_specs_norm) and med_spec_norm in req_specs_norm

            candidates.append({
                "medecin": med,
                "score": round(score * 100, 2),
                "match_specialite": match_specialite,
                "specialite": _safe_text(getattr(med, "specialite", "") or "—"),
            })

        candidates.sort(
            key=lambda row: (
                -row["score"],
                0 if row["match_specialite"] else 1,
                (row["medecin"].nom or "").lower(),
                (row["medecin"].prenom or "").lower(),
            )
        )

        rows.append({
            "poste": poste,
            "poste_nom": _safe_text(poste.nom or ""),
            "heure_debut": poste.heure_debut.strftime("%H:%M") if poste.heure_debut else "—",
            "heure_fin": poste.heure_fin.strftime("%H:%M") if poste.heure_fin else "—",
            "min_personnel": min_personnel,
            "current_count": current_count,
            "missing_count": missing_count,
            "required_specialites": [_safe_text(s) for s in req_specs_human],
            "top_candidates": candidates[:3],
            "proposed_affectations": proposed_affectations,
        })

    identity = _get_user_identity_labels(request.user)

    return render(request, "scheduler/ai_recommendations.html", {
        "rows": rows,
        "target_date": target_date,
        "y": y,
        "m": m,
        "day": target_date.day,
        "month_label": _month_label(y, m),
        "is_manager": _is_manager(request.user),
        "welcome_message": identity.get("welcome_message", ""),
        "user_role_label": identity.get("user_role_label", ""),
        "ai_enabled": ai_enabled,
        "error_message": "" if ai_enabled else "Le modèle IA n'est pas encore entraîné. Lance : python manage.py train_schedule_ai",
    })


@login_required
def apply_ai_recommendation_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    if request.method != "POST":
        return redirect("calendar")

    if not _planning_tables_ready():
        messages.error(request, "Les tables du planning ne sont pas prêtes.")
        return redirect("calendar")

    if load_model is None or predict_score is None:
        messages.error(request, "Le module IA n'est pas disponible.")
        return redirect("calendar")

    model = load_model()
    if model is None:
        messages.error(request, "Le modèle IA n'est pas encore entraîné. Lance : python manage.py train_schedule_ai")
        return redirect("calendar")

    try:
        poste_id = int(request.POST.get("poste_id"))
        y = int(request.POST.get("y"))
        m = int(request.POST.get("m"))
        day = int(request.POST.get("day"))
        target_date = dt.date(y, m, day)
    except Exception:
        messages.error(request, "Paramètres invalides.")
        return redirect("calendar")

    poste = get_object_or_404(Poste, pk=poste_id)
    jour, _ = Jour.objects.get_or_create(date=target_date)

    existing_affectations = list(
        Affectation.objects
        .select_related("id_medecin", "id_poste", "id_jour")
        .filter(id_jour__date=target_date)
    )

    current_count = sum(1 for aff in existing_affectations if aff.id_poste_id == poste.id_poste)
    min_personnel = int(poste.min_personnel or 0)
    missing_count = max(0, min_personnel - current_count)

    if missing_count <= 0:
        messages.info(request, "Ce poste est déjà complet pour cette date.")
        return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={day}")

    def _predict_safe(med, poste_obj, day_date):
        try:
            return float(predict_score(model, med, poste_obj, day_date))
        except Exception:
            return 0.0

    def _has_overlap_same_day(medecin, poste_obj):
        for aff in existing_affectations:
            if aff.id_medecin_id != medecin.id_medecin:
                continue
            if _times_overlap(
                aff.heure_debut_effective,
                aff.heure_fin_effective,
                poste_obj.heure_debut,
                poste_obj.heure_fin,
            ):
                return True
        return False

    medecins = list(Medecin.objects.all().order_by("nom", "prenom"))
    best_medecin = None
    best_score = -1.0

    for med in medecins:
        if _medecin_has_active_indisponibilite_for_date(med, target_date):
            continue

        if _has_overlap_same_day(med, poste):
            continue

        score = _predict_safe(med, poste, target_date)
        if score > best_score:
            best_score = score
            best_medecin = med

    if best_medecin is None:
        messages.error(request, "Aucun médecin disponible pour cette recommandation.")
        return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={day}")

    exists_same_slot = Affectation.objects.filter(
        id_jour=jour,
        id_poste=poste,
        id_medecin=best_medecin,
        heure_debut_effective=poste.heure_debut,
        heure_fin_effective=poste.heure_fin,
    ).exists()

    if exists_same_slot:
        messages.info(request, "Cette recommandation est déjà appliquée.")
        return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={day}")

    affectation = Affectation.objects.create(
        id_jour=jour,
        id_poste=poste,
        id_medecin=best_medecin,
        heure_debut_effective=poste.heure_debut,
        heure_fin_effective=poste.heure_fin,
        statut="PROPOSE",
    )

    _create_planning_log(
        action="AI_RECOMMENDATION_APPLIED",
        description=(
            f"Application d'une recommandation IA sur le poste "
            f"{poste.nom} du {target_date} : Dr {best_medecin.nom} {best_medecin.prenom} "
            f"(score IA {round(best_score * 100, 2)}%)."
        ),
        actor_user=request.user,
        medecin=best_medecin,
        target_type="Affectation",
        target_id=affectation.id_affectation,
        after_data=_serialize_affectation(affectation),
    )

    _notify_medecin_account(
        medecin=best_medecin,
        titre="Nouvelle proposition de créneau par IA",
        message=(
            f"Un créneau vous a été proposé pour le {target_date} "
            f"sur le poste {poste.nom} de "
            f"{poste.heure_debut.strftime('%H:%M') if poste.heure_debut else '—'} à "
            f"{poste.heure_fin.strftime('%H:%M') if poste.heure_fin else '—'}."
        ),
        link=reverse("calendar"),
        type_notification="PLANNING_CHANGE",
    )

    messages.success(
        request,
        f"Recommandation IA appliquée : Dr {best_medecin.nom} {best_medecin.prenom} "
        f"({round(best_score * 100, 2)}%)."
    )
    return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={day}")


@login_required
def validate_ai_recommendation_view(request, id_affectation: int):
    denied = _require_manager(request)
    if denied:
        return denied

    affectation = get_object_or_404(
        Affectation.objects.select_related("id_jour", "id_poste", "id_medecin"),
        pk=id_affectation,
    )

    if request.method != "POST":
        return redirect("calendar")

    before_data = _serialize_affectation(affectation)
    affectation.statut = "VALIDE"
    affectation.save(update_fields=["statut"])

    _create_planning_log(
        action="AI_RECOMMENDATION_VALIDATED",
        description=(
            f"Validation d'une proposition IA pour le poste "
            f"{affectation.id_poste.nom if affectation.id_poste else '—'} "
            f"du {affectation.id_jour.date if affectation.id_jour else '—'} : "
            f"Dr {affectation.id_medecin.nom if affectation.id_medecin else '—'} "
            f"{affectation.id_medecin.prenom if affectation.id_medecin else ''}."
        ),
        actor_user=request.user,
        medecin=affectation.id_medecin,
        target_type="Affectation",
        target_id=affectation.id_affectation,
        before_data=before_data,
        after_data=_serialize_affectation(affectation),
    )

    _notify_medecin_account(
        medecin=affectation.id_medecin,
        titre="Proposition IA validée",
        message=(
            f"Votre créneau proposé pour le {affectation.id_jour.date if affectation.id_jour else '—'} "
            f"sur le poste {affectation.id_poste.nom if affectation.id_poste else '—'} a été validé."
        ),
        link=reverse("calendar"),
        type_notification="PLANNING_CHANGE",
    )

    y = affectation.id_jour.date.year if affectation.id_jour and affectation.id_jour.date else dt.date.today().year
    m = affectation.id_jour.date.month if affectation.id_jour and affectation.id_jour.date else dt.date.today().month
    d = affectation.id_jour.date.day if affectation.id_jour and affectation.id_jour.date else dt.date.today().day

    messages.success(request, "La proposition IA a été validée.")
    return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={d}")


@login_required
def cancel_ai_recommendation_view(request, id_affectation: int):
    denied = _require_manager(request)
    if denied:
        return denied

    affectation = get_object_or_404(
        Affectation.objects.select_related("id_jour", "id_poste", "id_medecin"),
        pk=id_affectation,
    )

    if request.method != "POST":
        return redirect("calendar")

    before_data = _serialize_affectation(affectation)

    y = affectation.id_jour.date.year if affectation.id_jour and affectation.id_jour.date else dt.date.today().year
    m = affectation.id_jour.date.month if affectation.id_jour and affectation.id_jour.date else dt.date.today().month
    d = affectation.id_jour.date.day if affectation.id_jour and affectation.id_jour.date else dt.date.today().day

    medecin = affectation.id_medecin
    poste_nom = affectation.id_poste.nom if affectation.id_poste else "—"
    target_date = affectation.id_jour.date if affectation.id_jour else "—"

    affectation.delete()

    _create_planning_log(
        action="AI_RECOMMENDATION_CANCELLED",
        description=(
            f"Annulation d'une proposition IA pour le poste {poste_nom} "
            f"du {target_date}."
        ),
        actor_user=request.user,
        medecin=medecin,
        target_type="Affectation",
        target_id=before_data.get("id_affectation"),
        before_data=before_data,
        after_data=None,
    )

    _notify_medecin_account(
        medecin=medecin,
        titre="Proposition IA annulée",
        message=(
            f"La proposition de créneau pour le {target_date} "
            f"sur le poste {poste_nom} a été annulée."
        ),
        link=reverse("calendar"),
        type_notification="PLANNING_CHANGE",
    )

    messages.success(request, "La proposition IA a été annulée.")
    return redirect(f"{reverse('ai_recommendations')}?y={y}&m={m}&day={d}")


@login_required
def generate_month_schedule_specialites(request):
    denied = _require_manager(request)
    if denied:
        return denied

    today = dt.date.today()
    y = int(request.GET.get("y", request.POST.get("y", today.year)))
    m = int(request.GET.get("m", request.POST.get("m", today.month)))

    try:
        call_command("generate_month_schedule_specialites", y=y, m=m, replace="all")
        messages.success(request, f"Planning généré pour {_month_label(y, m)}.")
    except Exception as exc:
        messages.error(request, f"Erreur lors de la génération automatique : {exc}")

    return redirect(f"{reverse('calendar')}?y={y}&m={m}")
@login_required
def admin_medecin_create_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    if request.method == "POST":
        form = MedecinAdminForm(request.POST)
        if form.is_valid():
            medecin = form.save()
            messages.success(request, f"Dr {medecin.nom} {medecin.prenom} ajouté avec succès.")
            return redirect("admin_medecins_list")
    else:
        form = MedecinAdminForm()

    return render(request, "scheduler/admin_medecin_form.html", {
        "form": form,
        "page_title": "Ajouter un médecin",
        "submit_label": "Ajouter",
        "is_manager": True,
    })


@login_required
def admin_medecin_update_view(request, pk):
    denied = _require_manager(request)
    if denied:
        return denied

    medecin = get_object_or_404(Medecin, pk=pk)

    if request.method == "POST":
        form = MedecinAdminForm(request.POST, instance=medecin)
        if form.is_valid():
            medecin = form.save()
            messages.success(request, f"Dr {medecin.nom} {medecin.prenom} modifié avec succès.")
            return redirect("admin_medecins_list")
    else:
        form = MedecinAdminForm(instance=medecin)

    return render(request, "scheduler/admin_medecin_form.html", {
        "form": form,
        "page_title": "Modifier un médecin",
        "submit_label": "Enregistrer",
        "is_manager": True,
    })


@login_required
def admin_medecin_delete_view(request, pk):
    denied = _require_manager(request)
    if denied:
        return denied

    medecin = get_object_or_404(Medecin, pk=pk)

    if request.method == "POST":
        nom = f"{medecin.nom} {medecin.prenom}".strip()
        medecin.delete()
        messages.success(request, f"Dr {nom} supprimé avec succès.")
        return redirect("admin_medecins_list")

    return render(request, "scheduler/admin_medecin_confirm_delete.html", {
        "medecin": medecin,
        "is_manager": True,
    })
@login_required
def admin_affectations_list_view(request):
    denied = _require_manager(request)
    if denied:
        return denied

    today = dt.date.today()
    y = int(request.GET.get("y", today.year))
    m = int(request.GET.get("m", today.month))

    return redirect(f"{reverse('calendar')}?y={y}&m={m}")