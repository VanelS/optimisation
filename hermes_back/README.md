# Hermès Back — Fin'sAIght

API de **contrôle de données financières** HERMES : exécution de contrôles versionnés sur des fichiers sources, revue des anomalies ligne à ligne et suivi du calendrier des contrôles.

La référence technique à jour est [`BACKEND.md`](BACKEND.md).

---

## Table des matières

- [Présentation](#présentation)
- [Architecture](#architecture)
- [Prérequis](#prérequis)
- [Installation](#installation)
- [Configuration](#configuration)
- [Lancement](#lancement)
- [API Endpoints](#api-endpoints)
- [Tests](#tests)
- [Qualité du code](#qualité-du-code)
- [Structure du projet](#structure-du-projet)

---

## Présentation

Un *contrôle* est une définition JSON versionnée (`data/controls/<control_id>/vNNN.json`). Hermès Back expose une API REST permettant de :

1. **Ingérer** les fichiers sources d'un contrôle (Excel, CSV, `.dset` EasyMorph)
2. **Transformer** ces sources (fonction Python enregistrée, requête SQL exécutée dans DuckDB, ou simple recopie)
3. **Juger** chaque ligne par des règles (`ok` / `ko` / `pending`)
4. **Restituer** le résultat (classeur Excel, rapport PDF ou DOCX) et suivre la revue des anomalies

Trois contrôles sont livrés : `manual_entries_categorization`, `od_data_generation` et `section_setting`.

---

## Architecture

Les routes FastAPI (`app/api/`) confient chaque exécution à un pipeline en quatre étapes (`app/main_pipeline_control/`) :

```
HTTP Request
     │
     ▼
┌──────────────────────────┐
│  app/api                 │  ← Routes FastAPI, authentification SSO, droits
└────────────┬─────────────┘
             ▼
┌──────────────────────────┐
│  orchestrator            │  ← ExecutionRunner : lance et suit les exécutions
└────────────┬─────────────┘
             ▼
  step1_data_ingestion  →  step2_data_transformation  →  step3_process_control  →  step4_action
  (lecture des sources)    (Python ou SQL DuckDB)        (règles ok / ko)          (classeurs, rapports)
```

Le détail (cycle de vie, modèle de données, sécurité) est dans [`BACKEND.md`](BACKEND.md).

---

## Prérequis

- Python **3.12+**
- `pip` / `venv`

---

## Installation

```powershell
# 1. Cloner le projet et se placer dans le dossier
cd hermes_back

# 2. Créer le virtualenv
python -m venv .venv

# 3. Activer le virtualenv
.venv\Scripts\Activate.ps1

# 4. Installer les dépendances
pip install -r requirements.txt

# 5. Activer les hooks git versionnés (.githooks : gate scripts/validate.py)
python scripts/install_hooks.py
```

---

## Configuration

Copiez `.env.example` en `.env` et renseignez les valeurs :

```powershell
Copy-Item .env.example .env
notepad .env
```

### Variables clés

| Variable | Description |
|---|---|
| `SECRET_KEY` | Clé de signature des sessions Starlette |
| `APP_ORIGINS` | URLs autorisées en CORS (ex: `http://localhost:4200`) |
| `IS_DEV_MODE` | `True` = bypass OAuth (mode local sans SSO) |
| `ROLE_ADMIN` / `ROLE_USER` / `ROLE_USER_MANAGER` | Noms des rôles OAuth GAAP |
| `CLIENT_ID` / `CLIENT_SECRET` | Credentials OAuth GAAP |
| `TOKEN_URI` / `AUTHORIZATION_URI` / `USER_INFO_URI` / `JWKS_URI` | Endpoints OAuth |
| `REDIRECT_URI` | Callback OAuth (ex: `http://localhost:8000/api/openid`) |

> **Note :** `DATA_BASE_PATH` est défini directement dans `app/config.py` (chemin absolu vers les données 012).

---

## Lancement

```powershell
# Mode développement (reload automatique)
.\start.ps1

# Mode production (4 workers, sans reload)
.\start.ps1 -Prod

# Port personnalisé
.\start.ps1 -Port 8080

# Accessible sur le réseau
.\start.ps1 -HostAddr 0.0.0.0
```

Une fois démarré :

| URL | Description |
|---|---|
| `http://127.0.0.1:8000/api/health` | Health check |
| `http://127.0.0.1:8000/docs` | Documentation Swagger UI |
| `http://127.0.0.1:8000/redoc` | Documentation Redoc |

---

## API Endpoints

La liste complète des routes, avec leurs droits, est dans [`BACKEND.md`](BACKEND.md) (section 5) et dans la documentation Swagger du serveur.

| Préfixe | Rôle |
|---|---|
| `/api/login`, `/api/openid`, `/api/me`, `/api/logout`, `/api/session` | Connexion SSO et session |
| `/api/controls` | Contrôles, versions, règles, lancement d'une exécution |
| `/api/executions` | Résultats d'une exécution, exports, revue des lignes |
| `/api/inputs`, `/api/templates` | Fichiers sources et modèles de rapport |
| `/api/dashboard`, `/api/schedules`, `/api/closing` | Tableau de bord, calendrier, clôture |
| `/api/ai`, `/api/assistant` | Chat sur les résultats et assistant |
| `/api/admin` | Console d'administration |
| `/api/logs` | Journal d'activité (clé d'API) |

---

## Tests

```powershell
# Lancer tous les tests
pytest

# Avec verbosité
pytest -v

# Un fichier spécifique
pytest tests/unit/test_categorization_rules_export.py -v
```

### Structure des tests

Les tests sont dans `tests/unit/`, un fichier par module ou par comportement. Le `conftest.py` racine positionne `IS_DEV_MODE=true` avant tout import de l'application.

---

## Qualité du code

Le projet utilise **[pre-commit](https://pre-commit.com/)** pour garantir la qualité du code à chaque commit.

### Hooks configurés

| Hook | Rôle |
|---|---|
| `ruff` | Linting + auto-fix (remplace flake8, isort, pyupgrade) |
| `ruff-format` | Formatage automatique (remplace black) |
| `trailing-whitespace` | Supprime les espaces en fin de ligne |
| `end-of-file-fixer` | Assure une newline finale sur chaque fichier |
| `check-toml` / `check-yaml` | Valide la syntaxe des fichiers de config |
| `check-merge-conflict` | Bloque les marqueurs de conflit git oubliés |
| `check-added-large-files` | Bloque les fichiers > 500 Ko |
| `debug-statements` | Détecte les `print()` / `` oubliés |
| `no-commit-to-branch` | Interdit de committer directement sur `main`/`master` |

### Utilisation

```powershell
# Les hooks s'exécutent automatiquement à chaque git commit

# Lancer manuellement sur tout le projet
.venv\Scripts\pre-commit run --all-files

# Lancer un hook spécifique
.venv\Scripts\pre-commit run ruff --all-files
```

> La configuration ruff (longueur de ligne à 140, règles ignorées) est définie dans `pyproject.toml`.

### Gate de validation (harnais anti-régression)

Les hooks versionnés dans `.githooks/` (activés par `python scripts/install_hooks.py`) appellent `scripts/validate.py` :

| Commande | Usage | Contenu |
|---|---|---|
| `python scripts/validate.py --fast` | pre-commit | fichiers protégés, hygiène (reprise des hooks généraux sans réseau), ruff strict (`E4,E7,E9,F,ASYNC`), `ruff format --check`, cliquet ruff, pattern de logging, tests ciblés |
| `python scripts/validate.py --full` | pre-push (~10 min) | fast complet + cliquet mypy + `pytest` complet |

- Cliquet : `scripts/quality-baseline.json` fige les violations ruff/mypy existantes (comptes par fichier et règle) ; seules les nouvelles échouent.
- Quarantaine : `tests/known-failures.txt` liste les tests déjà rouges (passés en `--deselect`) ; seule une nouvelle défaillance échoue.
- Fichiers protégés : `scripts/protected-files.json`, validation humaine par `HERMES_ALLOW_PROTECTED=1`.
- Régénération des baselines (humain uniquement) : `--write-baseline` et `--update-known-failures`.
- `core.hooksPath` rend inactif le hook du framework `pre-commit` ; `.pre-commit-config.yaml` reste utilisable à la main.

---

## Structure du projet

```
hermes_back/
├── app/
│   ├── main.py                  # CLI : run, show, serve
│   ├── config.py                # Seul module qui lit l'environnement
│   ├── api/                     # Routes FastAPI ; app.py monte l'application
│   ├── core/                    # Base de données, migrations, dépôt des contrôles, suivi
│   ├── domain/                  # Logique pure : calendrier, audit, catégorisation
│   ├── infrastructure/          # Journal d'activité
│   ├── jobs/                    # Génération quotidienne des occurrences
│   ├── main_pipeline_control/   # Pipeline : ingestion, transformation, règles, action
│   ├── models/                  # Modèles SQLAlchemy
│   ├── prompts/                 # Prompts versionnés
│   ├── schemas/                 # Schémas Pydantic
│   ├── services/                # Services métier (ai/, auth/, stores/, readers/…)
│   └── utils/
├── tests/                       # Suite de tests pytest
├── scripts/                     # Gate validate.py, outils de maintenance et de ML
├── tools/                       # Extraction de connaissances et de règles
├── start.ps1                    # Script de lancement (Windows)
├── .env.example                 # Template des variables d'environnement
├── pyproject.toml               # Config ruff + pytest
└── requirements.txt             # Dépendances Python
```
