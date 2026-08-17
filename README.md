# Hospital.fr — Systeme intelligent de planification medicale

Application web Django de planification des gardes hospitalieres, avec un
moteur de contraintes metier, un module ML de prediction de risque de
perturbation, un solveur d'optimisation combinatoire (OR-Tools CP-SAT), et
une gestion complete des remplacements et indisponibilites.

## Sommaire

- [Ce qui a change dans cette passe de travail](#ce-qui-a-change-dans-cette-passe-de-travail)
- [Architecture IA / ML](#architecture-ia--ml)
- [Prerequis](#prerequis)
- [Installation](#installation)
- [Generer un planning](#generer-un-planning)
- [Tests](#tests)
- [Structure du projet](#structure-du-projet)
- [Limites connues](#limites-connues)

## Ce qui a change dans cette passe de travail

### IA / ML

- **Fuite de donnees corrigee** dans le modele RandomForest
  (`planning/ai/history_predictor.py`). Avant : le label d'entrainement
  etait un simple seuil sur le score de compatibilite, qui etait AUSSI une
  feature d'entree — le modele n'apprenait donc rien de reel. Desormais, le
  label vient de faits reellement enregistres par l'application (statuts
  `A_REPLANIFIER` / `REMPLACEMENT`), avec un vrai split train/test et des
  metriques honnetes (ROC AUC ~0.73 sur donnees de demonstration, contre un
  score artificiellement quasi-parfait auparavant).
- **Modele persiste et rechargé** (`joblib`, `planning/ai/models/`) plutot
  que re-entraine silencieusement en memoire a chaque appel.
- **Solveur CP-SAT (OR-Tools) branche** — `planning/ai/cpsat_optimizer.py`
  et la commande `generate_month_schedule_cpsat`. `ortools` etait declare
  dans `requirements.txt` mais jamais utilise (voir
  `legacy/planning/optimizer.py`, l'ancienne tentative jamais branchee).
  Le planning du mois est desormais decide simultanement par un vrai
  solveur d'optimisation combinatoire, avec une equite mensuelle prouvee
  mathematiquement plutot qu'approchee par une heuristique gloutonne.
- **Simulation de fatigue enfin utilisee**
  (`planning/ai/fatigue_simulator.py` existait deja mais n'etait appele
  nulle part). Elle penalise desormais reellement le score du generateur
  glouton, et une methode `get_fatigue_alerts()` permet a l'administration
  de voir les medecins en risque de surcharge.
- **Bug majeur trouve et corrige** : la fonction reellement utilisee par
  les vues de remplacement (`_get_available_replacement_candidates` dans
  `planning/views.py`) n'a jamais utilise
  `planning/services/replacement_engine.py` malgre son nom — ce dernier
  n'est importe nulle part dans l'application. La vraie fonction calculait
  la compatibilite de facon binaire ("meme specialite = 100%, sinon 65%")
  et n'utilisait jamais le modele IA. Corrige : compatibilite nuancee
  (`planning.ai.skill_matrix`) et score IA desormais integres dans la vraie
  recommandation affichee a l'ecran.
- **Bug d'affichage trouve et corrige** : le template
  `indisponibilite_replacements.html` attendait des champs
  (`workload_hours_week`, `total_month_affectations`, `reasons`...) que la
  fonction ne fournissait pas — ces informations s'affichaient vides en
  production malgre leur presence dans le HTML.

### Technique / securite

- `scheduler/settings.py` reecrit : `SECRET_KEY` et mot de passe
  PostgreSQL ne sont plus codes en dur, tout passe par des variables
  d'environnement (`.env`, voir `.env.example`). `DEBUG=False` par defaut.
- `DB_ENGINE=sqlite` permet de developper/tester sans PostgreSQL installe.
- `.gitignore` ajoute (absent auparavant : le `.env` reel, les caches
  Python et les bases locales pouvaient etre commits par erreur).
- Code mort archive dans `legacy/` (rien supprime) : ancien prototype
  `auto_scheduler.py`, `rl_scheduler.py` (vide), `explainability.py`
  (schema de features desynchronise du pipeline reel),
  `planning/optimizer.py` (tentative CP-SAT jamais branchee),
  `replacement_engine.py` (jamais importe), plusieurs commandes de
  generation redondantes.
- **17 tests automatises** (`planning/tests/`) couvrant specifiquement les
  regressions corrigees : fuite de donnees ML, integration de la fatigue,
  solveur CP-SAT, compatibilite nuancee des remplacements, securite de la
  configuration.

## Architecture IA / ML

```
                    Generation mensuelle du planning
                                  |
             +--------------------+--------------------+
             |                                          |
             v                                          v
  generate_month_schedule_specialites      generate_month_schedule_cpsat
  (moteur glouton, par defaut)              (solveur CP-SAT, OR-Tools)
             |                                          |
  planning/ai/constraint_optimizer.py        planning/ai/cpsat_optimizer.py
  - contraintes dures (repos, charge,        - toutes les affectations du
    specialite, indisponibilites)              mois decidees simultanement
  - score local par candidat, incluant       - equite mensuelle prouvee
    desormais la fatigue cumulee               mathematiquement (ecart
    (planning/ai/fatigue_simulator.py)         min/max minimise)
             |                                          |
             +--------------------+--------------------+
                                  |
                                  v
                    Base de donnees (Affectation)
                                  |
                                  v
              planning/ai/history_predictor.py (RandomForest)
              - label = perturbation reelle enregistree (statuts
                A_REPLANIFIER / REMPLACEMENT), pas une regle circulaire
              - modele persiste (planning/ai/models/*.pkl)
                                  |
                    +-------------+-------------+
                    |                           |
                    v                           v
        ai_recommendations_view      _get_available_replacement_candidates
        (suggestions pour un         (planning/views.py — la vraie fonction
         poste/jour donne)            de remplacement, utilise desormais
                                       le meme modele que ci-dessus)
```

## 6 modules IA supplementaires (2e passe de travail)

En plus du coeur IA/ML de la premiere passe (voir ci-dessus), 6 modules
supplementaires, courants dans les vrais systemes hospitaliers :

1. **Preferences medecin apprises** (`planning/ai/preference_model.py`,
   modele `MedecinPreference`) -- combine preferences declarees et un score
   d'aversion nuit/week-end appris sur l'historique reel (indisponibilites
   correlees aux creneaux), pondere par un niveau de confiance
   proportionnel au volume de donnees disponibles. Branche dans le score
   du moteur glouton (remplace un ancien booleen fige par un score continu).
2. **Prediction d'absenteisme** (`planning/ai/absence_predictor.py`) --
   RandomForest predisant le risque qu'un medecin declare une
   indisponibilite sur une semaine donnee, a partir de la saisonnalite et
   de son taux d'absence historique.
3. **Prediction de burnout** (`planning/ai/burnout_predictor.py`) -- modele
   distinct de la simulation de fatigue instantanee
   (`fatigue_simulator.py`) : apprend la relation entre charge de travail
   cumulee (7/28/90 jours) et arret maladie survenant dans les 3 semaines
   suivantes, sur l'historique reel.
4. **Prevision de charge** (`planning/ai/demand_forecaster.py`) --
   regression saisonniere (statsmodels) sur l'historique des affectations
   par poste, avec detection des periodes de tension a venir.
5. **Explicabilite SHAP** (`planning/ai/shap_explainer.py`) -- vraies
   valeurs SHAP (TreeExplainer) sur le modele RandomForest de
   `history_predictor.py`, en complement des regles simplifiees de
   `explain_prediction()`.
6. **Moteur de planning par renforcement** (`planning/ai/rl_scheduler.py`)
   -- comblait un stub vide depuis le debut du projet. Implemente un
   apprentissage par difference temporelle (TD(0)) sur l'historique reel
   rejoue comme trajectoire sequentielle par medecin, expose comme 3e
   moteur de generation (`generate_month_schedule_rl`), aux cotes du
   glouton et de CP-SAT.

Commandes associees :
```bash
python manage.py update_medecin_preferences   # recalcule les scores d'aversion appris
python manage.py train_rl_scheduler            # entraine la table de valeurs RL
python manage.py generate_month_schedule_rl --y 2026 --m 6 --replace all
```

## Prerequis

- Python 3.12+
- PostgreSQL (production) — ou rien du tout en developpement/tests
  (`DB_ENGINE=sqlite`)

## Installation

```bash
python -m venv .venv312
source .venv312/bin/activate      # Windows : .venv312\Scripts\activate

pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
# Editez .env : generez une vraie valeur pour DJANGO_SECRET_KEY :
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Pour developper sans PostgreSQL, dans `.env` :
```
DB_ENGINE=sqlite
```

Puis :
```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Generer un planning

**Moteur glouton (par defaut, rapide)** :
```bash
python manage.py generate_month_schedule_specialites --y 2026 --m 6 --replace all
```

**Solveur CP-SAT (equite mathematiquement optimale, plus lent)** :
```bash
python manage.py generate_month_schedule_cpsat --y 2026 --m 6 --replace all --time-limit 30
```

**Entrainer/mettre a jour le modele IA** (a relancer periodiquement, par
exemple via une tache planifiee mensuelle, pour que les predictions restent
a jour avec l'historique reel) :
```bash
python manage.py train_schedule_ai
```

## Tests

```bash
python manage.py test planning.tests
```

Couvre notamment :
- l'absence de fuite de donnees dans le modele ML
  (`test_history_predictor.py`)
- l'integration reelle de la simulation de fatigue
  (`test_constraint_optimizer.py`)
- la faisabilite et l'equite du solveur CP-SAT (`test_cpsat_optimizer.py`)
- la compatibilite nuancee et le score IA dans les vraies recommandations
  de remplacement (`test_replacement_candidates.py`)
- l'absence de secrets codes en dur (`test_settings_security.py`)

## Structure du projet

```
scheduler/settings.py         Configuration (variables d'environnement)
planning/models.py            Medecin, Poste, Jour, Affectation, Indisponibilite...
planning/views.py             Vues (dont la vraie logique de remplacement)
planning/ai/
  constraint_optimizer.py     Moteur glouton (defaut), avec fatigue integree
  cpsat_optimizer.py          Solveur CP-SAT (OR-Tools)
  history_predictor.py        Modele RandomForest (risque de perturbation)
  fatigue_simulator.py        Simulation de fatigue cumulee (desormais utilisee)
  skill_matrix.py             Matrice de compatibilite specialite/poste
planning/services/
  replacement_engine.py       NON UTILISE par l'application (voir plus haut) ;
                               conserve pour reference, code equivalent a
                               celui reellement actif dans views.py
planning/tests/                Suite de tests automatises
legacy/                        Anciens prototypes et code mort, conserves
                                pour reference (non utilises)
```

## Limites connues

- Le solveur CP-SAT est plus lent que le moteur glouton sur de gros
  effectifs/mois longs (limite de temps configurable via `--time-limit`,
  au-dela il peut renvoyer une solution non-optimale mais faisable).
- Le modele ML necessite un minimum d'historique reel (perturbations
  enregistrees) pour depasser le mode "amorcage" (bootstrap) : sur une
  installation neuve, les scores IA restent approximatifs jusqu'a
  accumulation de donnees reelles.
- `planning/services/replacement_engine.py` n'est plus utilise par
  l'application (voir ci-dessus) : le supprimer completement necessiterait
  de confirmer qu'aucun script externe ne l'importe.
