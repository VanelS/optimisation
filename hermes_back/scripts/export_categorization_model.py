"""Offline CLI: verify a trained candidate and print the checksum to pin at deployment.

Example: .venv\Scripts\python.exe scripts/export_categorization_model.py
  --root C:\trusted-data --model candidate.json --taxonomy taxonomy.json
  [--output bundle.json]

The candidate (decision tree or LightGBM format) is fully re-validated through the same loader as production\n(format, payload digest, libraries, taxonomy).
With --output, a byte-identical copy is created (never overwritten, inside root).
The printed SHA-256 is the value for CATEGORIZATION_ML_BUNDLE_SHA256.
No registry, promotion or deployment is performed.
"""
from __future__ import annotations
import argparse
import hashlib
import sys
from pathlib import Path
def main(argv: list[str] | None = None) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.domain.categorization_ml_data import parse_json, read_bounded
    from app.domain.categorization_ml_lgbm import MAX_ARTIFACT_BYTES, load_artifact
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--taxonomy", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve(strict=True)
    output = None
    if args.output is not None:
        output = (root / args.output).resolve()
        if not output.is_relative_to(root) or not output.parent.is_dir() or output.exists():
            parser.error("Output must be a new file inside root")
    taxonomy = parse_json(read_bounded(args.taxonomy, root))
    model_path = (root / args.model).resolve(strict=True)
    if not model_path.is_relative_to(root):
        parser.error("Model must be inside root")
    load_artifact(model_path.name, model_path.parent, taxonomy)
    content = read_bounded(args.model, root, MAX_ARTIFACT_BYTES)
    if output is not None:
        with output.open("xb") as stream:
            stream.write(content)
    print(f"Bundle verified: sha256={hashlib.sha256(content).hexdigest()}" + (f"; copy: {args.output}" if output else ""))
if __name__ == "__main__":
    main()

