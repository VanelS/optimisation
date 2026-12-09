"""Offline CLI: complete attested inputs + effective taxonomy -> candidate JSON.

Example: .venv\Scripts\python.exe scripts/train_categorization_model.py
  --root C:\trusted-data --input history.csv --taxonomy taxonomy.json
  --output candidate.json --report report.json

The default algorithm is the decision tree; ``--algorithm lgbm`` trains the LightGBM model.\nRoot must exist; every path is confined to it, outputs must not exist. CSV/JSON
columns and attestations are documented in app.domain.categorization_ml_data.
No campaign API, job, deployment, workflow or automatic promotion is performed.
"""
from __future__ import annotations
import argparse
import os
import sys
from pathlib import Path
# Single-threaded numerics: reproducible training and no oversubscription (set before numpy/LightGBM load).
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.domain.categorization_ml import load_model, save_model, train
    from app.domain.categorization_ml_data import FEATURES, canonical, import_records, parse_json, prepare_snapshot, read_bounded
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--taxonomy", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--algorithm", choices=("tree", "lgbm"), default="tree")
    parser.add_argument("--features", nargs="+", choices=FEATURES, default=list(FEATURES))
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    report_path = (root / args.report).resolve()
    output_path = (root / args.output).resolve()
    if (
        not report_path.is_relative_to(root)
        or not output_path.is_relative_to(root)
        or not output_path.parent.is_dir()
        or not report_path.parent.is_dir()
        or report_path.exists()
        or output_path.exists()
        or report_path == output_path
    ):
        parser.error("Outputs must be distinct new files inside root")
    taxonomy = parse_json(read_bounded(args.taxonomy, root))
    snapshot = prepare_snapshot(import_records(args.input, root), taxonomy, tuple(args.features))
    if args.algorithm == "lgbm":
        from app.domain.categorization_ml_lgbm import load_lgbm, save_lgbm, train_lgbm
        model, report = train_lgbm(snapshot, args.seed)
        size = save_lgbm(model, args.output, root)
        loaded = load_lgbm(args.output, root, taxonomy)
        print(f"LightGBM artifact: {size} bytes")
    else:
        model, report = train(snapshot, args.seed)
        save_model(model, args.output, root)
        loaded = load_model(args.output, root, taxonomy)
    probes = [example.features for example in snapshot.examples]
    if loaded.predict(probes) != model.predict(probes):
        raise ValueError("Export roundtrip equivalence failed; candidate must not be used")
    with report_path.open("x", encoding="utf-8") as stream:
        stream.write(canonical(report) + "\n")
    print(f"Candidate only: {args.output}; report: {args.report}; {len(snapshot.examples)} admissible examples")
if __name__ == "__main__":
    main()

