"""Extract knowledge base from Manual Entries Repository Sugestion FVv1.xlsx to categorization_knowledge.json.

Usage:
    python -m tools.extract_categorization_knowledge
    # or
    python hermes_back/tools/extract_categorization_knowledge.py

Output: hermes_back/data/controls/manual_entries_categorization/categorization_knowledge.json
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any
import openpyxl
_SCRIPT_DIR = Path(__file__).resolve().parent
_HERMES_BACK = _SCRIPT_DIR.parent
_DEFAULT_EXCEL_PATH = Path(r"C:\Users\BAN00NC\Downloads\Manual Entries Repository Sugestion FVv1.xlsx")
_OUTPUT_PATH = _HERMES_BACK / "data" / "controls" / "manual_entries_categorization" / "categorization_knowledge.json"
_RULES_PATH = _HERMES_BACK / "data" / "controls" / "manual_entries_categorization" / "categorization_rules.json"
SHEET_TO_CANONICAL = {
    "BO System Problem": "BO System problem",
    "FO System Problem": "FO System problem",
    "Books transferts": "Books transferts",
    "Capital invoicing": "Capital invoicing",
    "Credit": "Provisions",
    "Cut OFF": "Cut off",
    "D1 PnL": "D1 PnL",
    "Depreciations": "Depreciations",
    "Hedging": "Hedging",
    "Input error": "Input Error",
    "Issuance Sections": "Issuance Sections",
    "M&CR Valuation Correction": "M&CR Valuation Correction",
    "Netting of assets liabilities ": "Netting of assets/liabilities outstanding",
    "Others": "Others",
    "PnL Reversal": "Pnl reversal",
    "Problems of interpretation acc": "Problems of interpretation/accounting schemes",
    "Provisions": "Provisions",
    "Realized Correction": "Realized Correction",
    "Reclassifications": "Reclassifications",
    "Valuation Correction": "Valuation Correction",
    "Specific packages": "Specific packages",
}
NOTES_SHEETS = {
    "Books transferts": "Transfer between sections. Submacro is typically dynamic ('{Section} vs {Mnemo_External_Party_FM}'). Total transfer net amount must sum to 0.",
    "Input error": "Human error in processing (wrong OD imputed without reversion, wrong provic, wrong accounting scheme). Submacro dynamic by BU.",
    "Issuance Sections": "Spread OCCA and issuance sections. Submacro typically BU3_BU5_ShortName & Section.",
    "PnL Reversal": "P&L reallocation from a local section to a foreign section (Paris -> New York or Asia) in consolidated results. Submacro BU3_BU5_ShortName.",
    "Specific packages": "Specific accounting packages. Put package name in submacro field.",
}
def clean_str(val: Any) -> str:
    if val is None:
        return ""
    text = str(val).strip()
    return "" if text.lower() == "none" else text
def extract_knowledge(excel_path: Path = _DEFAULT_EXCEL_PATH, output_path: Path = _OUTPUT_PATH) -> dict[str, Any]:
    if not excel_path.exists():
        raise FileNotFoundError(f"Excel file not found at: {excel_path}")
    with open(_RULES_PATH, "r", encoding="utf-8") as f:
        rules_meta = json.load(f)
    canonical_macros = rules_meta.get("macro_categories", [])
    canonical_mapping = rules_meta.get("macro_submacro_mapping", {})
    wb = openpyxl.load_workbook(str(excel_path), data_only=True)
    # Initialize categories dict
    categories_kb: dict[str, dict[str, Any]] = {}
    for macro in canonical_macros:
        categories_kb[macro] = {
            "macro_category": macro,
            "description": "",
            "notes": "",
            "submacro_categories": {},
            "known_submacros_from_rules": canonical_mapping.get(macro, []),
        }
    # Add notes for note-only sheets
    for sheet_name, notes_text in NOTES_SHEETS.items():
        canonical_macro = SHEET_TO_CANONICAL.get(sheet_name)
        if canonical_macro and canonical_macro in categories_kb:
            categories_kb[canonical_macro]["notes"] = notes_text
    total_submacros_extracted = 0
    for sheet_name in wb.sheetnames:
        if sheet_name == "Synthese" or sheet_name in NOTES_SHEETS:
            continue
        ws = wb[sheet_name]
        canonical_macro = SHEET_TO_CANONICAL.get(sheet_name)
        if not canonical_macro:
            continue
        # Find header row containing SUBMACRO
        header_row = None
        submacro_col = None
        for r in range(1, 10):
            for c in range(1, 10):
                cell_val = clean_str(ws.cell(r, c).value).upper()
                if "SUBMACRO" in cell_val:
                    header_row = r
                    submacro_col = c
                    break
            if header_row:
                break
        if not header_row or not submacro_col:
            continue
        # Map header columns
        header_map: dict[str, int] = {}
        for c in range(1, ws.max_column + 1):
            h_text = clean_str(ws.cell(header_row, c).value).lower()
            if not h_text:
                continue
            if "pnl vs bs" in h_text or "pnl and bs" in h_text or "pnl" in h_text and c < submacro_col:
                header_map["pnl_bs"] = c
            elif "submacro" in h_text:
                header_map["submacro"] = c
            elif "definition" in h_text:
                header_map["definition"] = c
            elif "financing" in h_text:
                header_map["financing"] = c
            elif "equity market" in h_text or "(em)" in h_text:
                header_map["equity_market"] = c
            elif "fixed income" in h_text or "(fi)" in h_text:
                header_map["fixed_income"] = c
            elif "transveral" in h_text or "transversal" in h_text:
                header_map["transversal"] = c
            elif "identify" in h_text or "synthese od" in h_text:
                header_map["identification_hints"] = c
            elif "actual rule" in h_text:
                header_map["actual_rule"] = c
            elif "sugestion" in h_text or "suggestion" in h_text:
                header_map["suggestion"] = c
        # Extract rows
        for r in range(header_row + 1, ws.max_row + 1):
            submacro_name = clean_str(ws.cell(r, submacro_col).value)
            if not submacro_name:
                continue
            definition = clean_str(ws.cell(r, header_map.get("definition", 0)).value) if "definition" in header_map else ""
            pnl_bs = clean_str(ws.cell(r, header_map.get("pnl_bs", 0)).value) if "pnl_bs" in header_map else ""
            financing = clean_str(ws.cell(r, header_map.get("financing", 0)).value) if "financing" in header_map else ""
            equity = clean_str(ws.cell(r, header_map.get("equity_market", 0)).value) if "equity_market" in header_map else ""
            fixed_income = clean_str(ws.cell(r, header_map.get("fixed_income", 0)).value) if "fixed_income" in header_map else ""
            transversal = clean_str(ws.cell(r, header_map.get("transversal", 0)).value) if "transversal" in header_map else ""
            hints = clean_str(ws.cell(r, header_map.get("identification_hints", 0)).value) if "identification_hints" in header_map else ""
            actual_rule = clean_str(ws.cell(r, header_map.get("actual_rule", 0)).value) if "actual_rule" in header_map else ""
            suggestion = clean_str(ws.cell(r, header_map.get("suggestion", 0)).value) if "suggestion" in header_map else ""
            # Desk contexts
            desk_contexts: dict[str, str] = {}
            if financing and financing.lower() != "not applicable":
                desk_contexts["Financing"] = financing
            if equity and equity.lower() != "not applicable":
                desk_contexts["Equity Market"] = equity
            if fixed_income and fixed_income.lower() != "not applicable":
                desk_contexts["Fixed Income"] = fixed_income
            if transversal and transversal.lower() != "not applicable":
                desk_contexts["Transversal"] = transversal
            submacro_item = {
                "name": submacro_name,
                "scope_pnl_bs": pnl_bs,
                "definition": definition,
                "desk_contexts": desk_contexts,
                "identification_hints": hints,
                "actual_rule_summary": actual_rule,
                "suggestion": suggestion,
            }
            categories_kb[canonical_macro]["submacro_categories"][submacro_name] = submacro_item
            total_submacros_extracted += 1
    result = {
        "version": "1.0",
        "description": "Knowledge repository of manual entries macro and submacro categories extracted from business repository",
        "total_macro_categories": len(canonical_macros),
        "total_submacros_extracted": total_submacros_extracted,
        "categories": categories_kb,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"Extracted {total_submacros_extracted} submacros across {len(canonical_macros)} macro categories.")
    print(f"Saved to: {output_path}")
    return result
if __name__ == "__main__":
    extract_knowledge()

