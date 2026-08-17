from django import forms
from django.contrib.auth.models import User

from .models import Affectation, Indisponibilite, Jour, Medecin, MedecinAccount, Poste


def _build_medecin_username(medecin: Medecin) -> str:
    return f"2026{medecin.id_medecin:04d}"


class MedecinAccountCreateForm(forms.Form):
    medecin = forms.ModelChoiceField(
        queryset=Medecin.objects.all().order_by("nom", "prenom"),
        label="Médecin",
    )

    username = forms.CharField(
        max_length=150,
        required=False,
        label="Identifiant",
        help_text="Laisser vide pour générer automatiquement un identifiant du type 2026XXXX.",
    )

    password = forms.CharField(
        widget=forms.PasswordInput,
        label="Mot de passe",
        help_text="Définir le mot de passe initial du médecin.",
    )

    is_active = forms.BooleanField(
        required=False,
        initial=True,
        label="Compte actif",
    )

    def clean_username(self):
        return (self.cleaned_data.get("username") or "").strip()

    def clean(self):
        cleaned_data = super().clean()
        medecin = cleaned_data.get("medecin")
        username = cleaned_data.get("username")

        if medecin and not username:
            cleaned_data["username"] = _build_medecin_username(medecin)

        username = cleaned_data.get("username")
        if username:
            existing_user = User.objects.filter(username=username).first()
            existing_link = MedecinAccount.objects.filter(medecin=medecin).first()

            if existing_user and not existing_link:
                raise forms.ValidationError(f"L'identifiant '{username}' existe déjà.")

            if existing_user and existing_link and existing_link.user_id != existing_user.id:
                raise forms.ValidationError("Ce médecin est déjà lié à un autre compte utilisateur.")

        return cleaned_data

    def save(self):
        medecin = self.cleaned_data["medecin"]
        username = self.cleaned_data["username"]
        password = self.cleaned_data["password"]
        is_active = self.cleaned_data["is_active"]

        account_link = MedecinAccount.objects.filter(medecin=medecin).first()

        if account_link:
            user = account_link.user
            user.username = username
            user.first_name = medecin.prenom or ""
            user.last_name = medecin.nom or ""
            user.is_active = is_active
            if password:
                user.set_password(password)
            user.save()
            return account_link

        user, _ = User.objects.get_or_create(
            username=username,
            defaults={
                "first_name": medecin.prenom or "",
                "last_name": medecin.nom or "",
                "is_active": is_active,
                "is_staff": False,
                "is_superuser": False,
            },
        )

        user.first_name = medecin.prenom or ""
        user.last_name = medecin.nom or ""
        user.is_active = is_active
        user.set_password(password)
        user.save()

        link, _ = MedecinAccount.objects.get_or_create(
            user=user,
            defaults={"medecin": medecin},
        )

        if link.medecin_id != medecin.id_medecin:
            link.medecin = medecin
            link.save(update_fields=["medecin"])

        return link


class MedecinAccountLinkForm(forms.Form):
    user = forms.ModelChoiceField(
        queryset=User.objects.all().order_by("username"),
        label="Utilisateur",
    )
    medecin = forms.ModelChoiceField(
        queryset=Medecin.objects.all().order_by("nom", "prenom"),
        label="Médecin",
    )

    def clean(self):
        cleaned_data = super().clean()
        user = cleaned_data.get("user")
        medecin = cleaned_data.get("medecin")

        if user and MedecinAccount.objects.filter(user=user).exists():
            raise forms.ValidationError("Cet utilisateur est déjà lié à un médecin.")

        if medecin and MedecinAccount.objects.filter(medecin=medecin).exists():
            raise forms.ValidationError("Ce médecin est déjà lié à un utilisateur.")

        return cleaned_data

    def save(self):
        return MedecinAccount.objects.create(
            user=self.cleaned_data["user"],
            medecin=self.cleaned_data["medecin"],
        )


class AffectationEditForm(forms.ModelForm):
    class Meta:
        model = Affectation
        fields = [
            "id_jour",
            "id_poste",
            "id_medecin",
            "heure_debut_effective",
            "heure_fin_effective",
            "statut",
        ]
        labels = {
            "id_jour": "Jour",
            "id_poste": "Poste",
            "id_medecin": "Médecin",
            "heure_debut_effective": "Début",
            "heure_fin_effective": "Fin",
            "statut": "Statut",
        }
        widgets = {
            "heure_debut_effective": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
            "heure_fin_effective": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["id_jour"].queryset = Jour.objects.all().order_by("date")
        self.fields["id_poste"].queryset = Poste.objects.all().order_by("nom")
        self.fields["id_medecin"].queryset = Medecin.objects.all().order_by("nom", "prenom")

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("heure_debut_effective")
        end = cleaned_data.get("heure_fin_effective")

        if start and end and start >= end:
            raise forms.ValidationError("L'heure de fin doit être strictement supérieure à l'heure de début.")

        return cleaned_data


class AffectationStatusForm(forms.Form):
    STATUT_CHOICES = [
        ("AUTO", "AUTO"),
        ("PROPOSE", "PROPOSÉ"),
        ("VALIDE", "VALIDÉ"),
        ("MODIFIE", "MODIFIÉ"),
        ("ANNULE", "ANNULÉ"),
        ("A_REPLANIFIER", "À REPLANIFIER"),
    ]

    statut = forms.ChoiceField(choices=STATUT_CHOICES, label="Statut")


class MonthSelectionForm(forms.Form):
    annee = forms.IntegerField(min_value=2020, max_value=2100, label="Année")
    mois = forms.IntegerField(min_value=1, max_value=12, label="Mois")


class MedecinAdminForm(forms.ModelForm):
    class Meta:
        model = Medecin
        fields = [
            "nom",
            "prenom",
            "specialite",
            "anciennete",
        ]
        labels = {
            "nom": "Nom",
            "prenom": "Prénom",
            "specialite": "Spécialité",
            "anciennete": "Ancienneté",
        }


class IndisponibiliteForm(forms.ModelForm):
    class Meta:
        model = Indisponibilite
        fields = [
            "medecin",
            "date_debut",
            "date_fin",
            "type_indisponibilite",
            "raison",
            "commentaire",
            "is_active",
        ]
        labels = {
            "medecin": "Médecin",
            "date_debut": "Date de début",
            "date_fin": "Date de fin",
            "type_indisponibilite": "Type",
            "raison": "Motif court",
            "commentaire": "Motif détaillé / commentaire",
            "is_active": "Active",
        }
        widgets = {
            "date_debut": forms.DateInput(attrs={"type": "date"}),
            "date_fin": forms.DateInput(attrs={"type": "date"}),
            "raison": forms.TextInput(attrs={"placeholder": "Ex. Congé, formation, arrêt maladie..."}),
            "commentaire": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "Précisez le motif de l'indisponibilité.",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        current_user = kwargs.pop("current_user", None)
        super().__init__(*args, **kwargs)

        self.fields["medecin"].queryset = Medecin.objects.all().order_by("nom", "prenom")

        if current_user and current_user.is_authenticated and not (current_user.is_staff or current_user.is_superuser):
            try:
                medecin = current_user.medecin_account.medecin
                self.fields["medecin"].queryset = Medecin.objects.filter(id_medecin=medecin.id_medecin)
                self.fields["medecin"].initial = medecin
                self.fields["medecin"].disabled = True
                self.fields["is_active"].initial = True
                self.fields["is_active"].disabled = True
            except Exception:
                pass

    def clean_raison(self):
        return (self.cleaned_data.get("raison") or "").strip()

    def clean_commentaire(self):
        return (self.cleaned_data.get("commentaire") or "").strip()

    def clean(self):
        cleaned_data = super().clean()
        date_debut = cleaned_data.get("date_debut")
        date_fin = cleaned_data.get("date_fin")
        raison = cleaned_data.get("raison")
        commentaire = cleaned_data.get("commentaire")

        if date_debut and date_fin and date_fin < date_debut:
            raise forms.ValidationError("La date de fin doit être supérieure ou égale à la date de début.")

        if not raison and not commentaire:
            raise forms.ValidationError("Veuillez renseigner au moins un motif : raison courte ou commentaire.")

        return cleaned_data


class IndisponibiliteRefusForm(forms.Form):
    motif_refus = forms.CharField(
        label="Motif du refus",
        widget=forms.Textarea(attrs={"rows": 4, "placeholder": "Expliquez pourquoi la demande est refusée."}),
    )

    def clean_motif_refus(self):
        value = (self.cleaned_data.get("motif_refus") or "").strip()
        if not value:
            raise forms.ValidationError("Veuillez saisir un motif de refus.")
        return value


class AdminPlanningFilterForm(forms.Form):
    medecin = forms.ModelChoiceField(
        queryset=Medecin.objects.all().order_by("nom", "prenom"),
        required=False,
        label="Médecin",
    )
    poste = forms.ModelChoiceField(
        queryset=Poste.objects.all().order_by("nom"),
        required=False,
        label="Poste",
    )
    date_debut = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}), label="Date début")
    date_fin = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}), label="Date fin")
    statut = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Tous"),
            ("AUTO", "AUTO"),
            ("PROPOSE", "PROPOSÉ"),
            ("VALIDE", "VALIDÉ"),
            ("MODIFIE", "MODIFIÉ"),
            ("ANNULE", "ANNULÉ"),
            ("A_REPLANIFIER", "À REPLANIFIER"),
        ],
        label="Statut",
    )


class MedecinDeleteForm(forms.Form):
    confirm = forms.BooleanField(label="Je confirme la suppression de ce médecin")