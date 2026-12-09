"""Benchmark de l'évaluation des règles de catégorisation (données synthétiques, hors suite pytest).

Usage :
    .venv\\Scripts\\python.exe scripts/bench_categorization.py [--rows 13000] [--rules 113] [--ast-share 0.1] [--profile]

Mesure ``_evaluate_pass`` (passe 1) : référence ligne à ligne, puis chemin rapide. Sans réseau, IA/ML non sollicités.
La répartition legacy/AST réelle des règles est inconnue : ajuster ``--ast-share``. Le gain n'est pas validé
en production tant qu'un run réel n'est pas chronométré.
"""
from __future__ import annotations
import argparse
import cProfile
import importlib
import json
import pstats
import random
import sys
import time
from pathlib import Path
from typing import Any
import pandas as pd
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))
DEFAULT = "Missing"
_TRANSFORM = "app.main_pipeline_control.step2_data_transformation.transform"
mec = importlib.import_module(f"{_TRANSFORM}.manual_entries_categorization")
parse_expression = importlib.import_module(f"{_TRANSFORM}.easymorph_expression").parse_expression
def build_rows(count: int, seed: int) -> pd.DataFrame:
    rng = random.Random(seed)
    desks = [f"DESK{i}" for i in range(40)]
    return pd.DataFrame(
        {
            "Key": [f"K{i}" for i in range(count)],
            "Desk": [rng.choice(desks) for _ in range(count)],
            "Label": [rng.choice(["Alpha swap", "beta fee", "GAMMA adj", "", "delta"]) + f" {rng.randint(0, 50)}" for _ in range(count)],
            "Code": [f"{rng.choice('ABCD')}-{rng.randint(0, 99)}" for _ in range(count)],
            "Account": [str(rng.randint(100000, 100200)) for _ in range(count)],
            "Amount": [rng.choice([None, 1.0, 2.5, 100.0]) for _ in range(count)],
        }
    )
def build_rules(count: int, ast_share: float, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rules: list[dict[str, Any]] = []
    for rid in range(1, count + 1):
        conditions: list[dict[str, Any]] = [
            {"column": "Account", "op": "in", "value": [str(rng.randint(100000, 100200)) for _ in range(3)]}
        ]
        kind = rng.choice(["eq", "contains", "starts_with", "neq"])
        column, value = {
            "eq": ("Desk", f"DESK{rng.randint(0, 39)}"),
            "contains": ("Label", rng.choice(["ALPHA", "FEE", "ADJ"])),
            "starts_with": ("Code", rng.choice("ABCD")),
            "neq": ("Desk", f"DESK{rng.randint(0, 39)}"),
        }[kind]
        conditions.append({"column": column, "op": kind, "value": value})
        rule: dict[str, Any] = {
            "rule_id": rid,
            "macro_category": f"M{rid % 12}",
            "submacro_category": rng.choice([f"S{rid}", "{dynamic: [Desk]}", "{dynamic: [Label] & ' ' & [Code]}"]),
            "conditions": conditions,
        }
        if rng.random() < 0.1:
            rule["submacro_conditions"] = [{"column": "Code", "op": "starts_with", "value": "A"}]
        if rng.random() < ast_share:
            rule["conditions"] = [
                {"expression_version": 1, "expression": parse_expression(f"[Desk] = 'DESK{rng.randint(0, 39)}' and [Code] <> ''")}
            ]
            if rng.random() < 0.5:
                rule["submacro_category"] = "{expression_v1:" + json.dumps(parse_expression("[Desk] & '-' & [Code]")) + "}"
        rules.append(rule)
    return rules
def run_pass(df: pd.DataFrame, rules: list[dict[str, Any]]) -> dict[str, list[Any]]:
    n = len(df)
    out: dict[str, list[Any]] = {
        "macro": [DEFAULT] * n,
        "submacro": [DEFAULT] * n,
        "rule_id": [None] * n,
        "conflict": [False] * n,
        "macro_conflict": [False] * n,
        "submacro_conflict": [False] * n,
    }
    mec._evaluate_pass(
        df,
        rules,
        [True] * n,
        out["macro"],
        out["submacro"],
        out["rule_id"],
        out["conflict"],
        out["macro_conflict"],
        out["submacro_conflict"],
        DEFAULT,
    )
    return out
def timed(df: pd.DataFrame, rules: list[dict[str, Any]], vectorized: bool, profile: bool) -> tuple[float, dict[str, list[Any]]]:
    mec._VECTORIZED_RULES_ENABLED = vectorized
    profiler = cProfile.Profile() if profile else None
    start = time.perf_counter()
    if profiler:
        profiler.enable()
    result = run_pass(df, rules)
    if profiler:
        profiler.disable()
    elapsed = time.perf_counter() - start
    if profiler:
        print(f"--- profil {('rapide' if vectorized else 'référence')} ---")
        pstats.Stats(profiler).sort_stats("cumulative").print_stats(8)
    return elapsed, result
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=13000)
    parser.add_argument("--rules", type=int, default=113)
    parser.add_argument("--ast-share", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    df, rules = build_rows(args.rows, args.seed), build_rules(args.rules, args.ast_share, args.seed)
    print(f"{args.rows} lignes x {args.rules} règles (part AST {args.ast_share:.0%})")
    reference_time, reference = timed(df, rules, False, args.profile)
    fast_time, fast = timed(df, rules, True, args.profile)
    print(f"référence ligne à ligne : {reference_time:7.2f} s")
    print(f"chemin rapide           : {fast_time:7.2f} s  (x{reference_time / fast_time:.1f})")
    identical = fast == reference
    print(f"résultats identiques    : {identical}")
    return 0 if identical else 1
if __name__ == "__main__":
    raise SystemExit(main())

