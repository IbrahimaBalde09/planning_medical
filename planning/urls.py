from django.urls import path
from . import views

urlpatterns = [

    # =========================
    # CORE
    # =========================
    path("", views.calendar_view, name="calendar"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("parametres/", views.parametres_view, name="parametres"),

    # =========================
    # AUTH
    # =========================
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("deconnexion/", views.deconnexion_view, name="deconnexion"),

    # =========================
    # NOTIFICATIONS
    # =========================
    path("notifications/", views.notifications_list_view, name="notifications_list"),
    path("notifications/inbox/", views.intranet_inbox_view, name="intranet_inbox"),
    path("notifications/<int:pk>/read/", views.notification_mark_read_view, name="notification_mark_read"),
    path("notifications/read-all/", views.notifications_mark_all_read_view, name="notifications_mark_all_read"),

    # =========================
    # HISTORIQUE / RAPPORTS
    # =========================
    path("history/", views.history_view, name="history"),
    path("rapports/", views.rapports_view, name="rapports"),

    # =========================
    # INDISPONIBILITÉS
    # =========================
    path("indisponibilites/", views.indisponibilites_list_view, name="indisponibilites_list"),
    path("indisponibilites/ajouter/", views.indisponibilite_create_view, name="indisponibilite_create"),
    path("indisponibilites/<int:pk>/modifier/", views.indisponibilite_update_view, name="indisponibilite_update"),
    path("indisponibilites/<int:pk>/supprimer/", views.indisponibilite_delete_view, name="indisponibilite_delete"),
    path("indisponibilites/<int:pk>/accepter/", views.indisponibilite_accept_view, name="indisponibilite_accept"),
    path("indisponibilites/<int:pk>/refuser/", views.indisponibilite_refuse_view, name="indisponibilite_refuse"),
    path("indisponibilites/<int:pk>/remplacements/", views.indisponibilite_replacements_view, name="indisponibilite_replacements"),

    # =========================
    # AFFECTATIONS
    # =========================
    path("affectations/<int:id_affectation>/statut/", views.affectation_set_status, name="affectation_set_status"),
    path("affectations/<int:id_affectation>/remplacer/", views.affectation_replace_medecin_view, name="affectation_replace_medecin"),

    # =========================
    # EXPORTS
    # =========================
    path("exports/planning.csv", views.export_affectations_csv, name="export_affectations_csv"),
    path("exports/planning.pdf", views.export_planning_pdf, name="export_planning_pdf"),

    # =========================
    # ADMIN MÉTIER
    # =========================
    path("admin-metier/", views.admin_metier_home_view, name="admin_metier_home"),
    path("admin-metier/affectations/", views.admin_affectations_list_view, name="admin_affectations_list"),
    path("admin-metier/medecins/", views.admin_medecins_list_view, name="admin_medecins_list"),
    path("admin-metier/medecins/ajouter/", views.admin_medecin_create_view, name="admin_medecin_create"),
    path("admin-metier/medecins/<int:pk>/modifier/", views.admin_medecin_update_view, name="admin_medecin_update"),
    path("admin-metier/medecins/<int:pk>/supprimer/", views.admin_medecin_delete_view, name="admin_medecin_delete"),

    # =========================
    # IA PLANNING
    # =========================
    path("ia/recommandations/", views.ai_recommendations_view, name="ai_recommendations"),
    path("ia/appliquer/", views.apply_ai_recommendation_view, name="apply_ai_recommendation"),
    path("ia/valider/<int:id_affectation>/", views.validate_ai_recommendation_view, name="validate_ai_recommendation"),
    path("ia/annuler/<int:id_affectation>/", views.cancel_ai_recommendation_view, name="cancel_ai_recommendation"),

    # =========================
    # AUTO GÉNÉRATION
    # =========================
    path("auto-generer/", views.generate_month_schedule_specialites, name="generate_month_schedule_specialites"),
]