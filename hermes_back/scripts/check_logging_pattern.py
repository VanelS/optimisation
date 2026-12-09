"""
check_logging_pattern.py - Hook pre-commit

Verifie que tout fichier utilisant log_service respecte le pattern de logging :
- Tout bloc try contenant add_log(status='Ongoing') doit avoir un except Exception
- Cet except Exception doit appeler end_action() pour cloturer le log

Usage : python scripts/check_logging_pattern.py <fichier.py> [<fichier.py> ...]
Exit code 1 si une violation est detectee.
"""
from __future__ import annotations
import ast
import sys
from pathlib import Path
def _is_add_log_call(node: ast.expr) -> bool:
    """Retourne True si le noeud est un appel log_service.add_log(...)."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_log"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "log_service"
    )
def _is_end_action_call(node: ast.expr) -> bool:
    """Retourne True si le noeud est un appel log_service.end_action(...)."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("end_action", "end_action_by_id")
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "log_service"
    )
def _has_ongoing_status(call: ast.Call) -> bool:
    """Retourne True si add_log() est appele avec status 'Ongoing'."""
    for arg in call.args:
        if isinstance(arg, ast.Dict):
            for key, value in zip(arg.keys, arg.values):
                if isinstance(key, ast.Constant) and key.value == "status" and isinstance(value, ast.Constant) and value.value == "Ongoing":
                    return True
    for kw in call.keywords:
        if kw.arg == "description" and isinstance(kw.value, ast.Dict):
            for key, value in zip(kw.value.keys, kw.value.values):
                if isinstance(key, ast.Constant) and key.value == "status" and isinstance(value, ast.Constant) and value.value == "Ongoing":
                    return True
    return False
def _contains_call(nodes: list[ast.stmt], predicate) -> bool:
    """Recherche recursivement un appel correspondant au predicat."""
    for node in ast.walk(ast.Module(body=nodes, type_ignores=[])):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            if predicate(node.value):
                return True
    return False
def _has_except_exception(handlers: list[ast.ExceptHandler]) -> bool:
    """Retourne True si au moins un handler catch Exception (ou bare except)."""
    for handler in handlers:
        if handler.type is None:
            return True
        if isinstance(handler.type, ast.Name) and handler.type.id == "Exception":
            return True
        if isinstance(handler.type, ast.Tuple):
            for elt in handler.type.elts:
                if isinstance(elt, ast.Name) and elt.id == "Exception":
                    return True
    return False
def check_file(path: Path) -> list[str]:
    """Analyse un fichier Python et retourne la liste des violations."""
    source = path.read_text(encoding="utf-8")
    if "log_service" not in source:
        return []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as e:
        return [f"{path}:{e.lineno}: SyntaxError - {e.msg}"]
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        # Cherche un add_log avec status Ongoing dans le corps du try
        has_ongoing_add_log = False
        for stmt in ast.walk(ast.Module(body=node.body, type_ignores=[])):
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                if _is_add_log_call(stmt.value) and _has_ongoing_status(stmt.value):
                    has_ongoing_add_log = True
                    break
        if not has_ongoing_add_log:
            continue
        # Verifie qu'il y a un except Exception
        if not _has_except_exception(node.handlers):
            violations.append(f"{path}:{node.lineno}: try contenant add_log(Ongoing) sans 'except Exception'")
            continue
        # Verifie que chaque except Exception appelle end_action
        for handler in node.handlers:
            is_exception_handler = handler.type is None or (isinstance(handler.type, ast.Name) and handler.type.id == "Exception")
            if not is_exception_handler:
                continue
            if not _contains_call(handler.body, _is_end_action_call):
                violations.append(
                    f"{path}:{handler.lineno}: except Exception sans appel a end_action() - le log doit etre cloture en cas d'erreur"
                )
    return violations
def main(argv: list[str]) -> int:
    files = [Path(f) for f in argv if f.endswith(".py")]
    all_violations: list[str] = []
    for f in files:
        all_violations.extend(check_file(f))
    if all_violations:
        print("")
        print("[check-logging-pattern] Violations detectees :")
        print("")
        for v in all_violations:
            print("  x " + v)
        print("")
        print("Chaque bloc try contenant log_service.add_log(status='Ongoing') doit avoir :")
        print("  1. Un handler 'except Exception'")
        print("  2. Un appel log_service.end_action() dans ce handler")
        print("")
        return 1
    return 0
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

