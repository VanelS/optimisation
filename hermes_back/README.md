# Hermès Back — Fin'sAIght

API de contrôle financier **UC-012** : détection d'anomalies de paramétrage de sections entre les référentiels **Matisse/PROD**, **Book Manager** et **FDI**.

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

Hermès Back expose une API REST permettant de :

1. **Ingérer** les fichiers sources d'une période comptable (PROD/Matisse, Book Manager, FDI)
2. **Appliquer** un moteur de règles métier pour détecter les anomalies de paramétrage de sections
3. **Exporter** un fichier `SUN_Template.xlsx` prêt à l'envoi
4. **Auditer** chaque run avec un journal JSON horodaté

### Règles métier implémentées

| Code | Description |
|---|---|
| `STRUCT-001` | Structure de base — présence des colonnes obligatoires |
| `STRUCT-002` | Cohérence des clés entre PROD et Book Manager |
| `STRUCT-003` | Intégrité référentielle FDI |
| `SEC-C02-001` | Anomalie de paramétrage Section C02 — règle 1 |
| `SEC-C02-002` | Anomalie de paramétrage Section C02 — règle 2 |
| `SEC-C02-003` | Anomalie de paramétrage Section C02 — règle 3 |
| `SEC-C03-001` | Anomalie de paramétrage Section C03 — règle 1 |

---

## Architecture

L'application suit une architecture **hexagonale (Ports & Adapters)** stricte :

```
HTTP Request
     │
     ▼
┌─────────────┐
│   Routers   │  ← Traduction HTTP ↔ domaine (SRP)
└──────┬──────┘
       │
       ▼
┌─────────────────┐
│   Application   │  ← Orchestration des cas d'usage (Ctrl012Service)
└────────┬────────┘
         │
         ▼
┌──────────────┐
│    Domain    │  ← Règles métier pures, modèles, ports (interfaces)
└──────┬───────┘
       │
       ▼
┌──────────────────┐
│  Infrastructure  │  ← Loaders Excel, RuleEngine, SunExporter, AuditLogger
└──────────────────┘
```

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

# Mode production (2 workers, sans reload)
.\start.ps1 -Prod

# Port personnalisé
.\start.ps1 -Port 8080

# Accessible sur le réseau : mode production, avec le SSO configuré.
# En mode développement, seuls les clients locaux sont servis, où que le serveur écoute.
.\start.ps1 -Prod -HostAddr 0.0.0.0
```

Une fois démarré :

| URL | Description |
|---|---|
| `http://127.0.0.1:8000/` | Health check |
| `http://127.0.0.1:8000/docs` | Documentation Swagger UI |
| `http://127.0.0.1:8000/redoc` | Documentation Redoc |

---

## API Endpoints

### Contrôle UC-012 — `/api/ctrl012`

| Méthode | Endpoint | Description |
|---|---|---|
| `GET` | `/api/ctrl012/periods` | Liste les périodes disponibles dans `DATA_BASE_PATH` |
| `POST` | `/api/ctrl012/run` | Lance un contrôle sur une période |
| `GET` | `/api/ctrl012/runs` | Liste tous les runs (journal d'audit) |
| `GET` | `/api/ctrl012/runs/{run_id}` | Détail d'un run |
| `GET` | `/api/ctrl012/download/{run_id}/sun` | Télécharge le `SUN_Template.xlsx` |

#### Exemple — Lancer un contrôle

```bash
curl -X POST http://localhost:8000/api/ctrl012/run
  -H "Content-Type: application/json"
  -d '{"period": "30-06-2025", "comment": "Contrôle mensuel"}'
```

### OAuth — `/api`

| Méthode | Endpoint | Description |
|---|---|---|
| `GET` | `/api/login` | Redirige vers le SSO GAAP (ou bypass en `IS_DEV_MODE`) |
| `GET` | `/api/openid` | Callback OAuth — échange le code contre un token |

---

## Tests

```powershell
# Lancer tous les tests
pytest

# Avec verbosité
pytest -v

# Un fichier spécifique
pytest tests/test_rules.py -v
```

### Structure des tests

| Fichier | Scope |
|---|---|
| `test_rules.py` | Tests unitaires des 7 règles métier |
| `test_anomalies.py` | Tests unitaires du service d'anomalies |
| `test_ingestion.py` | Tests unitaires des loaders (Excel mock) |
| `test_ctrl012_integration.py` | Tests d'intégration du service UC-012 |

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
│   ├── main.py                  # Point d'entrée FastAPI & Composition Root
│   ├── config.py                # Chemins et constantes globales
│   ├── application/
│   │   └── ctrl012_service.py   # Orchestration UC-012
│   ├── domain/
│   │   ├── models.py            # Modèles métier (dataclasses)
│   │   ├── ports.py             # Interfaces (ABCs) — DIP
│   │   ├── errors.py            # Exceptions métier
│   │   └── rules/               # Une règle = un fichier (OCP)
│   ├── infrastructure/
│   │   ├── loaders/             # Lecteurs Excel (PROD, BM, FDI)
│   │   ├── validation/          # Validation fichiers & schémas
│   │   ├── rule_engine.py       # Moteur d'exécution des règles
│   │   ├── sun_exporter.py      # Export SUN_Template.xlsx
│   │   └── audit_logger.py      # Journal JSON des runs
│   ├── routers/
│   │   ├── ctrl012.py           # Routes UC-012
│   │   └── oauth.py             # Routes SSO
│   ├── models/
│   │   ├── requests.py          # Schémas Pydantic — entrées
│   │   └── responses.py         # Schémas Pydantic — sorties
│   └── services/                # Auth, sécurité, OAuth client
├── tests/                       # Suite de tests pytest
├── audit_logs/                  # Journaux JSON générés à l'exécution
├── tmp_exports/                 # Fichiers SUN_Template.xlsx générés
├── start.ps1                    # Script de lancement (Windows)
├── .env.example                 # Template des variables d'environnement
├── .pre-commit-config.yaml      # Configuration des hooks pre-commit
├── pyproject.toml               # Config ruff + pytest
├── requirements.txt             # Dépendances Python
└── Dockerfile                   # Image de déploiement OpenShift
```
