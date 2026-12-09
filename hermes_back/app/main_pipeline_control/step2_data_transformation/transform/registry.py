"""Le registre. Module PUR.

Contrat imposé à toute fonction enregistrée :

1. Signature `(sources: dict[str, pd.DataFrame], **params) -> pd.DataFrame`.
2. Aucun effet de bord : pas de réseau, pas d'I/O disque, pas d'horloge, pas de
   `random` non seedé.
3. Ne mute pas son entrée.
4. Conserve les colonnes `_source_*`, ou déclare `grain="aggregated"`.
5. Au moins un test unitaire.
6. Ne renvoie jamais un DataFrame vide en silence.

Un contrat UNIQUE, y compris en mono-source. Écarté : deux contrats (`(df)` en
mono, `(sources)` en multi) — moins verbeux dans le cas courant, mais le registre
aurait dû porter une métadonnée d'arité, l'agent créateur la comprendre, et le
nœud 2 choisir une branche. Le prix du contrat unique est `sources["data"].copy()`
en première ligne du cas simple.
"""
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar
import pandas as pd
Grain = Literal["row", "aggregated"]
class TransformNotFoundError(KeyError):
    """La référence demandée n'existe pas dans le registre."""
class RegistryContractError(TypeError):
    """Une fonction ne respecte pas le contrat du registre."""
# Le contrat réel est vérifié à l'enregistrement par `_check_signature` :
# premier paramètre nommé `sources`, le reste en mot-clé seulement. Un Protocol
# `__call__(self, sources, **params)` rendrait incompatible toute fonction déclarant
# ses paramètres par leur nom — c'est-à-dire toutes celles qu'on veut écrire.
TransformResult = pd.DataFrame | tuple[pd.DataFrame, dict[str, Any]]
Transformation = Callable[..., TransformResult]
RegisteredTransformation = TypeVar("RegisteredTransformation", bound=Transformation)
@dataclass(frozen=True)
class RegistryEntry:
    """Une transformation enregistrée."""
    name: str
    version: str
    function: Transformation
    grain: Grain
    docstring: str
    signature: str
    @property
    def reference(self) -> str:
        """« revenue.normalize@v2 »."""
        return f"{self.name}@{self.version}"
_REGISTRY: dict[str, RegistryEntry] = {}
def register(name: str, *, version: str, grain: Grain = "row") -> Callable[[RegisteredTransformation], RegisteredTransformation]:
    """Enregistre une transformation sous « nom@version ».

    Une version publiée ne se modifie jamais : une correction crée la suivante.
    L'enregistrement refuse d'écraser une référence existante — sinon deux modules
    importés dans un ordre différent donneraient deux comportements.
    """
    def decorator(function: RegisteredTransformation) -> RegisteredTransformation:
        reference = f"{name}@{version}"
        if reference in _REGISTRY:
            raise RegistryContractError(
                f"{reference} est déjà enregistrée. Une version publiée ne se modifie jamais : créer la version suivante."
            )
        _check_signature(function, reference)
        _REGISTRY[reference] = RegistryEntry(
            name=name,
            version=version,
            function=function,
            grain=grain,
            docstring=inspect.getdoc(function) or "",
            signature=str(inspect.signature(function)),
        )
        return function
    return decorator
def _check_signature(function: Transformation, reference: str) -> None:
    """Le premier paramètre s'appelle `sources`, et le reste est mot-clé seulement.

    Un contrôle mécanique vaut mieux qu'une convention : une fonction qui prend
    `df` en premier serait appelée avec un dictionnaire et échouerait au premier
    run réel, pas à l'enregistrement.
    """
    parameters = list(inspect.signature(function).parameters.values())
    if not parameters or parameters[0].name != "sources":
        raise RegistryContractError(
            f"{reference} : le premier paramètre doit s'appeler « sources » (reçu : {parameters[0].name if parameters else 'aucun'})"
        )
    for parameter in parameters[1:]:
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD):
            raise RegistryContractError(
                f"{reference} : le paramètre {parameter.name!r} doit être mot-clé "
                "seulement (placer * avant lui) — les params du JSON sont dépaquetés par nom."
            )
_TECHNICAL_MODULES = frozenset({"registry", "sql_registry"})
# État mutable de module, pas une constante : d'où le nom en minuscules.
_loaded_domains = False  # pylint: disable=invalid-name
def load_domains() -> None:
    """Importe une fois tous les modules de domaine de `src/transform/`.

    Sans découverte explicite, le registre a un contrat INVISIBLE : « avant
    d'appeler resolve(), quelqu'un doit avoir importé le bon module ». Ce contrat
    ne lève pas si on l'oublie, et il se casse au premier nettoyage d'imports —
    `from app.transform import revenue` paraît inutilisé, un linter le supprime, et
    le catalogue devient vide en production sans qu'aucun test ne le voie.
    """
    global _loaded_domains  # pylint: disable=global-statement
    if _loaded_domains:
        return
    _loaded_domains = True
    # pylint: disable=import-outside-toplevel
    # Imports locaux : la découverte n'a lieu qu'au premier appel, et les
    # remonter ferait importer pkgutil à.chaque import du registre.
    import importlib
    import pkgutil
    _pkg = "app.main_pipeline_control.step2_data_transformation.transform"
    package = importlib.import_module(_pkg)
    for info in pkgutil.iter_modules(package.__path__):
        if not info.ispkg and info.name not in _TECHNICAL_MODULES:
            importlib.import_module(f"{_pkg}.{info.name}")
def resolve(reference: str) -> RegistryEntry:
    """Résout « nom@version » ou lève avec le catalogue disponible."""
    load_domains()
    entry = _REGISTRY.get(reference)
    if entry is None:
        raise TransformNotFoundError(f"transformation inconnue : {reference!r}. Disponibles : {sorted(_REGISTRY) or 'aucune'}")
    return entry
def list_transformations() -> list[RegistryEntry]:
    """Catalogue complet, trié — sert l'outil `list_transforms` de l'agent."""
    load_domains()
    return sorted(_REGISTRY.values(), key=lambda e: e.reference)
def clear() -> None:
    """Vide le registre et suspend la découverte. Réservé aux tests."""
    global _loaded_domains  # pylint: disable=global-statement
    _REGISTRY.clear()
    _loaded_domains = True
