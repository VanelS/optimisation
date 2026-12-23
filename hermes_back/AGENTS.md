# AGENTS.md — hermes_back

## Projet

**Hermes Back** est l'API FastAPI (Python >= 3.12, SQLAlchemy, pandas) de Hermes : automatisation des controles financiers. Le front Angular est dans le repo voisin `hermes_front`.

Structure verifiee de `app/` : `api/` (routes), `core/` (base de donnees, migrations), `domain/`, `infrastructure/`, `jobs/`, `main_pipeline_control/` (pipeline et orchestrateur), `models/`, `prompts/`, `schemas/`, `services/` (dont `auth/`), `utils/`. Tests dans `tests/` (`api`, `core`, `integration`, `services`, `unit`). `pytest.ini` : `pythonpath = app`, `asyncio_mode = auto`. Le `conftest.py` racine positionne `IS_DEV_MODE=true` et exclut `tests/equivalence`, `tests/test_ingestion.py`, `tests/test_rules.py` de la collecte.

L'interpreteur de reference est `.venv` a la racine (`.venv\Scripts\python.exe`).

## Commandes de validation

Executer **avant tout commit** :

```bash
python scripts/validate.py --fast   # hooks pre-commit : quelques dizaines de secondes
python scripts/validate.py --full   # pre-push : ruff, mypy, pytest complet (~10 min)
```

Verifications ponctuelles :

```bash
.venv\Scripts\python.exe -m ruff check            # config pyproject.toml (ligne 140)
.venv\Scripts\python.exe -m ruff format --check
.venv\Scripts\python.exe -m pytest tests/unit/test_x.py -p no:cacheprovider
```

Ne pas lancer `pytest` complet en avant-plan avec un timeout court : la suite dure environ 8 min 30.

## Harnais anti-regression

Garde-fous deterministes, versionnes avec le code (source unique : `scripts/validate.py`) :

- `--fast` : `check_protected`, hygiene des fichiers modifies (espaces finaux, fin de fichier, JSON/YAML/TOML, marqueurs de conflit, fichiers > 500 Ko, `breakpoint`/`pdb`), `ruff --select E4,E7,E9,F,ASYNC` (zero tolerance, couvre la regle async-safety), `ruff format --check`, cliquet ruff, `scripts/check_logging_pattern.py`, tests correspondant aux fichiers modifies.
- `--full` (defaut) : fast + cliquet mypy + `pytest` complet. Au pre-push, ignore mypy et pytest si aucun fichier `app/`, `tests/`, `requirements*`, `pyproject.toml`, `pytest.ini`, `conftest.py` n'a change.
- **Cliquet** : `scripts/quality-baseline.json` fige les violations ruff et mypy existantes (comptes par `fichier::regle`). Seule une hausse ou une nouvelle cle echoue. Ne jamais regenerer ce fichier : `--write-baseline` est reserve aux humains.
- **Quarantaine** : `tests/known-failures.txt` liste les tests deja rouges (passes en `--deselect`). Ne jamais y ajouter d'entree pour masquer un echec. `--update-known-failures` est reserve aux humains.
- Hooks git (`.githooks/`, actives par `python scripts/install_hooks.py`) : pre-commit = fast, pre-push = full. Le hook du framework `pre-commit` devient inactif une fois `core.hooksPath` positionne.
- Fichiers proteges et harnais : liste dans `scripts/protected-files.json`, permissions `ask` dans `kilo.jsonc` (coherence verifiee par `scripts/check_protected.py`). Interdits a l'agent : `--no-verify`, `core.hooksPath`, `git stash`, `reset --hard`, `push --force`, `git clean`, `HERMES_ALLOW_PROTECTED`, `--write-baseline`, `--update-known-failures`, `--add-noqa`.
- Commandes Kilo : `/safe-change <tache>` (baseline, test d'abord, gate, revue) et `/validate [--fast|--full]`. Sous-agent `@guardian` : relecture du diff en lecture seule.
- Limite : le harnais n'est pas execute par Jenkins (qui lance `pytest`, Sonar, Checkmarx) ; `--no-verify` humain reste possible.

## Regles anti-regression

1. **Ne JAMAIS modifier un fichier sans avoir lu et compris son contenu complet.**
2. **Apres chaque modification, lancer `python scripts/validate.py --fast`** ; `--full` avant de rendre la main.
3. **Ne jamais supprimer ou renommer du code existant** sauf demande explicite.
4. **Principe du changement minimal** : ne toucher que les fichiers strictement necessaires, pas de refactoring non demande.
5. **Bug : test d'abord** : ecrire un test qui echoue et le montrer, puis corriger.
6. **Contrats API** (schemas Pydantic, routes, reponses) : retro-compatibles (champs ajoutes optionnels, aucun retire ni renomme).
7. **Ne jamais modifier sans validation humaine** les fichiers proteges :
   `Dockerfile`, `Jenkinsfile`, `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `pytest.ini`, `conftest.py`, `tests/conftest.py`, `app/config.py`, `app/config_control.py`, `app/api/app.py`, `app/api/auth.py`, `app/api/session.py`, `app/core/database.py`, `app/core/migrations/**`, `app/services/auth/**`, `app/schemas/**`.
   Validation accordee par l'utilisateur le 2026-12-10 pour `app/api/app.py` : montage du routeur de la console d'administration (`app/api/admin.py`).
   Validation accordee par l'utilisateur le 2026-12-10 pour `app/schemas/ai.py` et `app/config.py` : catalogue des modeles de chat gere depuis la console d'administration.
   Validation accordee par l'utilisateur le 2026-12-10 pour `app/schemas/assistant_api.py` : meme catalogue pour l'assistant.
   Validation accordee par l'utilisateur le 2026-12-11 pour `app/core/migrations/runner.py` : migration 50, colonne `reason_category` des dispositions (NXHMD75-3137).
   Validation accordee par l'utilisateur le 2026-12-17 pour `app/core/migrations/runner.py` : migration 51, colonne `datr_ticket_link` des evaluations de categorisation (ticket KURE du DATR, distinct de celui du CC&C).
   Validation accordee par l'utilisateur le 2026-12-18 pour `app/config.py` : `upload_max_bytes` porte a 500 Mo (classeurs de la route `/workbooks`).
   Validation accordee par l'utilisateur le 2026-12-18 pour `app/config.py` : reglages `hermes_run_isolation` (`process` par defaut) et `hermes_run_processes` (2) des executions en processus separe.
   Validation accordee par l'utilisateur le 2026-12-18 pour `requirements.txt` : `xlsxwriter==3.3.5` declare et fixe (ecriture rapide `xlsx_fast_rows`, qui s'appuie sur son etat interne).
   Validation accordee par l'utilisateur le 2026-12-18 pour `app/api/auth.py` : `GET /me` renvoie les profils metier `profiles` (ccc, datr), que le front lit pour montrer l'import Excel, la cloture et la reouverture des evaluations.
8. Ne pas ajouter de dependance sans demande explicite.
9. Ne pas toucher aux plans `.kilo/plans/` ni au travail en cours de l'utilisateur sans demande.
10. **Aucune fonctionnalite ne depend d'une liste en dur d'identifiants qui changent a l'usage** (numero de version d'un controle, identifiant de run, periode, utilisateur). Chaque import de mapping ou enregistrement de regles cree une version : une garde vise le controle ou un reglage, jamais un numero de version. Exception : un pilote explicitement borne, et alors la garde ne conditionne que ce pilote.
11. **Une garde ne sert qu'a ce pour quoi elle a ete ecrite.** Avant d'en reutiliser une (liste blanche, drapeau de pilote, quota), verifier tout ce qui en depend ; ne pas brancher une autre fonctionnalite dessus.
12. **Pas de degradation silencieuse.** Si une condition empeche d'ecrire une sortie dont un ecran depend, le run l'enregistre avec sa raison (metriques du run et log nomme), et la route qui lit cette sortie renvoie cette raison, pas un code generique.
13. **Tester avec un identifiant inconnu.** Toute fonctionnalite qui lit une version, un identifiant ou une taille a un test avec une valeur jamais vue (version suivante, fichier au-dela du seuil) qui prouve qu'elle marche encore ou qu'elle echoue en le disant.

Regles 10 a 13 ajoutees le 2026-12-23 apres le 409 `audit_unavailable` de l'ecran d'evaluation : le lien de categorisation dependait de la liste des versions v001/v004 de l'audit pilote.

## Conventions de code

### Async-safety (regle permanente, voir `~/.config/kilo/async-safety.md`)

- Aucun appel bloquant direct dans une `async def` : disque, Excel/CSV, pandas, client HTTP ou base synchrone, sous-processus, `time.sleep`, calcul lourd. Utiliser une API asynchrone, sinon `await run_in_threadpool(...)` (Starlette) ou `anyio.to_thread.run_sync(...)` ; un endpoint entierement synchrone peut etre un `def`.
- Ne pas partager une session SQLAlchemy ou un objet lie a un thread entre threads.
- Tout traitement deporte hors de la boucle a un test de non-regression deterministe (succes et erreur) prouvant qu'il s'execute hors de la boucle.
- Garder les endpoints de sante legers ; ne pas allonger les sondes pour masquer un blocage.
- Le gate verifie `ruff --select ASYNC` ; il ne remplace ni les tests de non-blocage ni la validation apres deploiement (charge CPU, memoire).

### Logging

Pattern verifie par `scripts/check_logging_pattern.py` (fichiers `app/`) : tout bloc `try` contenant `log_service.add_log(... status 'Ongoing')` doit avoir un `except Exception` qui appelle `log_service.end_action()` (ou `end_action_by_id()`).

### Style

- Ruff avec la config de `pyproject.toml` (ligne 140) ; `ruff format` propre sur tout le repo.
- Typage : mypy avec le plugin pydantic ; aucune nouvelle erreur par rapport a la baseline.
- Messages de commit en **francais**, atomiques : `feat(categorisation): ...`, `fix(...)`, `chore(harnais): ...`.

### Tests

- Fichiers `test_*.py` dans `tests/`, pytest avec `asyncio_mode = auto`.
- Les tests sont deterministes, sans reseau externe ; fixtures partagees dans `tests/conftest.py`.
- Les tests du harnais (`tests/unit/test_validate_scripts.py`) sont purs et rapides.
