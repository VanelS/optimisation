"""Rendu de templates — SANDBOXÉ.

Le code Python inline est écarté parce qu'il « met un exec() de code jamais relu au
cœur d'un outil bancaire ». Jinja2 est un INTERPRÉTEUR : rendre un `.html` uploadé
par n'importe qui avec un `Environment` par défaut réintroduit exactement ce qu'on
avait écarté.

    {{ cycler.__init__.__globals__.os.popen('cat ../../.env').read() }}

Extension `.html` valide, 2 Ko, aucun placeholder détecté, jamais rendu en dry-run
(qui force `action: false`). Au premier run réel : exécution de code sous l'identité
du backend, qui a accès en écriture à data/controls/, à data/db/hermes.db, aux
classeurs sources et à ANTHROPIC_API_KEY. L'API n'étant pas authentifiée (§1.3), le
template peut être déposé par n'importe qui.

Trois barrières cumulées, parce qu'aucune ne suffit seule :
1. `SandboxedEnvironment` au rendu, pour les deux moteurs ;
2. refus à l'upload de tout accès d'attribut suspect (`analyze_template`) ;
3. xhtml2pdf avec un `link_callback` qui refuse tout ce qui n'est pas `data:`.

Les imports de xhtml2pdf / docx / docxtpl sont LOCAUX et le restent : ce sont des
dépendances de groupe (`report`). Remontées en tête, elles feraient échouer
l'import de tout le module — donc du backend entier — sur une machine qui ne les
a pas, alors que seul le nœud 4 en a besoin.
"""

# pylint: disable=import-outside-toplevel

import io
import logging
from pathlib import Path
from typing import Any

from jinja2 import meta
from jinja2 import nodes as jinja_nodes
from jinja2.sandbox import SandboxedEnvironment

logger = logging.getLogger(__name__)


# Construite depuis les globales réellement exposées par Jinja, pas à la main : une
# liste écrite de mémoire oublie toujours un membre — `dict` manquait, et
# `{{ dict.fromkeys }}` faisait fuiter une adresse mémoire dans le PDF.
JINJA_GLOBALS = frozenset(SandboxedEnvironment().globals)
FORBIDDEN_GLOBALS = JINJA_GLOBALS | {"self"}
FORBIDDEN_FILTERS = frozenset({"attr"})


class DangerousTemplateError(ValueError):
    """Le template contient une construction refusée.

    Le fragment fautif est cité : un refus sans explication conduit l'utilisateur à
    tâtonner, puis à demander qu'on désactive la vérification.
    """


class ExternalResourceRefusedError(ValueError):
    """Le template demande une ressource hors du document."""


class SandboxContext(SandboxedEnvironment):
    """Bac à sable où un template LIT des données et n'appelle JAMAIS de méthode.

    `SandboxedEnvironment` bloque bien l'exécution de code, mais il autorise
    `{{ control.items }}` — qui rend « <built-in method items of dict object at
    0x1010cc0c0> ». Pas de RCE, mais une adresse mémoire dans un PDF envoyé à
    l'extérieur, et un message d'erreur qui mentait : la classe mère annonçait que
    seules les clés documentées étaient lisibles.

    La règle retenue est une LISTE BLANCHE de forme, pas une liste noire de noms :
    un template affiche des valeurs, donc tout attribut qui se révèle être un
    appelable est refusé. Une liste de noms interdits aurait oublié un membre — elle
    en avait déjà oublié un (`dict`), et c'est l'argument que le dépôt tient déjà
    pour DuckDB (§5.3b) et pour les identifiants de chemin (§11.1c).
    """

    def is_safe_attribute(self, obj: Any, attr: str, value: Any) -> bool:
        """Refuse les attributs privés et tout ce qui s'appelle."""
        if attr.startswith("_") or callable(value):
            return False
        return bool(super().is_safe_attribute(obj, attr, value))


def build_environment() -> SandboxContext:
    """L'environnement de rendu. UNIQUE point de construction."""
    return SandboxContext(autoescape=True)


def _is_dunder(name: object) -> bool:
    return isinstance(name, str) and name.startswith("__") and name.endswith("__")


def _reject(fragment: str) -> None:
    raise DangerousTemplateError(
        f"construction refusée dans le template : « {fragment} ». Un template ne peut "
        "lire que les clés documentées du contexte (control, run, counts, rates, "
        "rows_ko, rows_pending, rules)."
    )


def analyze_template(source: str) -> list[str]:
    """Refuse les constructions dangereuses et rend les variables attendues.

    L'analyse porte sur l'AST Jinja, JAMAIS sur le texte brut. Un fichier `.j2` est
    de l'HTML *contenant* des expressions : une recherche textuelle ne distingue pas
    un « __future__ » écrit dans un paragraphe d'un « __class__ » dans une
    expression, alors que seul le second s'évalue. Elle refuserait donc la
    documentation qui explique la règle — et on supprimerait la documentation, ou la
    règle.

    Ce contrôle vient EN PLUS du sandbox, pas à sa place : le sandbox protège à
    l'exécution, l'analyse protège à l'upload, c'est-à-dire au moment où
    l'utilisateur peut encore corriger son fichier.
    """
    tree = build_environment().parse(source)

    for access in tree.find_all(jinja_nodes.Getattr):
        if _is_dunder(access.attr):
            _reject(f".{access.attr}")
    for subscript in tree.find_all(jinja_nodes.Getitem):
        target = getattr(subscript.arg, "value", None)
        if _is_dunder(target):
            _reject(f"[{target!r}]")
    for filt in tree.find_all(jinja_nodes.Filter):
        if filt.name in FORBIDDEN_FILTERS:
            _reject(f"|{filt.name}")
    for variable in tree.find_all(jinja_nodes.Name):
        if variable.name in FORBIDDEN_GLOBALS:
            _reject(variable.name)

    return sorted(meta.find_undeclared_variables(tree))


def render_html(source: str, context: dict[str, Any]) -> str:
    """Rend un template HTML dans le bac à sable."""
    analyze_template(source)
    return build_environment().from_string(source).render(**context)


def _reject_external_resource(uri: str, rel: str) -> str:
    """``link_callback`` de xhtml2pdf : seules les données embarquées passent.

    Sans lui, un ``<img src="http://interne/…">`` fait du backend un proxy SSRF, et
    un ``file:///etc/passwd`` lit le disque. Les deux depuis un fichier uploadé.

    xhtml2pdf appelle ce callback avec (uri, rel) et attend un chemin ou une URI
    ``data:`` en retour. On refuse tout sauf ``data:``.
    """
    if uri.startswith("data:"):
        return uri
    raise ExternalResourceRefusedError(
        f"ressource externe refusée dans un template : {uri}. "
        "Seules les données embarquées (data:) sont autorisées — un template ne "
        "doit pouvoir atteindre ni le réseau ni le disque."
    )


def html_to_pdf(html: str, destination: Path, *, base_url: str | None = None) -> Path:
    """Convertit du HTML en PDF via xhtml2pdf — pur Python, sans dépendance système.

    xhtml2pdf s'appuie sur reportlab et ne nécessite ni GTK, ni Pango, ni Cairo.
    Il fonctionne tel quel sur Windows, Linux et macOS en environnement entreprise.
    """
    from xhtml2pdf import pisa  # import local : dépendance de groupe

    destination.parent.mkdir(parents=True, exist_ok=True)
    with open(destination, "wb") as out:
        result = pisa.CreatePDF(
            src=html,
            dest=out,
            link_callback=_reject_external_resource,
        )
    if result.err:
        logger.warning("xhtml2pdf a signalé %d erreur(s) lors de la conversion", result.err)
    return destination


def _full_docx_xml(document: Any) -> str:
    """Reconstitue tout le XML porteur de Jinja d'un .docx : corps, en-têtes, pieds.

    Trois pièges, chacun laissant passer une charge si on l'ignore :

    1. un .docx est une ARCHIVE ZIP — le lire comme du texte ne donne rien
       d'analysable ;
    2. Word éclate une balise `{{ … }}` en plusieurs « runs » XML au gré de la mise
       en forme ; sans `patch_xml`, un `{{ x.__class__ }}` coupé en deux passerait
       l'analyse et se recollerait au rendu ;
    3. les en-têtes et pieds de page sont des parties SÉPARÉES du document — une
       charge y est invisible si on n'analyse que le corps.
    """
    from docx import Document as DocumentDocx  # type: ignore[import-untyped]
    from docx.oxml import parse_xml  # type: ignore[import-untyped]

    # `_element` et `_part` sont les accesseurs que docxtpl utilise lui-même pour
    # cette opération (cf. get_undeclared_template_variables) : python-docx n'expose
    # pas d'API publique équivalente.
    # pylint: disable=protected-access
    temp_doc = DocumentDocx(document.template_file)
    xml = document.patch_xml(document.xml_to_string(temp_doc._element.body))
    for uri in (document.HEADER_URI, document.FOOTER_URI):
        for relation in temp_doc._part.rels.values():
            if relation.reltype == uri and relation.target_part.blob:
                xml += document.patch_xml(document.xml_to_string(parse_xml(relation.target_part.blob)))
    return str(xml)


def docx_template_source(content: bytes) -> str:
    """Le XML porteur de Jinja d'un .docx reçu en mémoire, prêt pour `analyze_template`.

    Sert l'upload (§8.2 étape 5), qui doit analyser le fichier AVANT de le poser sur
    disque : écrire d'abord reviendrait à stocker le fichier hostile en attendant de
    savoir s'il est acceptable.
    """
    from docxtpl import DocxTemplate

    return _full_docx_xml(DocxTemplate(io.BytesIO(content)))


def render_docx(template_path: Path, destination: Path, context: dict[str, Any]) -> Path:
    """Rend un .docx. `docxtpl` NE SANDBOXE PAS de lui-même.

    Sans `jinja_env` explicite, un .docx est aussi exécutable qu'un .html.
    """
    from docxtpl import DocxTemplate  # import local : dépendance de groupe

    document = DocxTemplate(str(template_path))
    analyze_template(_full_docx_xml(document))
    document.render(context, jinja_env=build_environment())
    destination.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(destination))
    return destination
