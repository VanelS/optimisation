"""Offline comparison/drift JSON CLI; all paths inside an existing trusted root."""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.domain.categorization_ml_data import MAX_BYTES, canonical, parse_json, read_bounded
    from app.domain.categorization_ml_evaluation import categorical_drift, compare_variants
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--kind", choices=("comparison", "drift"), default="comparison")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    output = (root / args.output).resolve()
    if not output.is_relative_to(root) or not output.parent.is_dir() or output.exists():
        parser.error("Output must be a new file inside root")
    if args.input.suffix.lower() != ".json":
        parser.error("Input must be JSON")
    payload = parse_json(read_bounded(args.input, root))
    if args.kind == "comparison":
        report = compare_variants(payload)
    else:
        if not isinstance(payload, dict) or set(payload) != {"current", "reference"}:
            parser.error("Drift input must contain current and reference (nullable)")
        report = categorical_drift(payload["current"], payload["reference"])
    content = canonical(report) + "\n"
    if len(content.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Report exceeds byte limit")
    with output.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print(f"Descriptive {args.kind} report: {args.output}; no activation")
if __name__ == "__main__":
    main()

