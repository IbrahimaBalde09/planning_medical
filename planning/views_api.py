from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from .models import Medecin

@login_required
def medecins_map(request):
    """
    Retourne un mapping "Dr Nom Prenom" -> "Spécialité"
    Ex: {"Dr Dupont Jean": "Cardiologue", ...}
    """
    data = {}
    for m in Medecin.objects.all().only("nom", "prenom", "specialite"):
        key = f"Dr {m.nom} {m.prenom}"
        data[key] = (m.specialite or "").strip()
    return JsonResponse(data, safe=True)