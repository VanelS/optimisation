import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../../core/api';
import { CategorizationRule } from '../../../../core/categorization-expression';
import { ControlVersionResponse } from '../../../../core/models';

export type FormulaDimension = 'macro' | 'submacro';
export type FormulaLang = 'fr' | 'en';

/** Where a formula does not compile: `position` is zero-based in the text typed. */
export interface FormulaDiagnostic {
  dimension: FormulaDimension;
  kind: string;
  position: number;
  message: string;
}

/** POST …/categorization-rules/formula/check: what the two formulas give. Nothing is saved. */
export interface RuleFormulaCheck {
  valid: boolean;
  diagnostics: FormulaDiagnostic[];
  /** The compiled rule, for the preview on the last run; null with a diagnostic. */
  rule: CategorizationRule | null;
  /** Sentence written by the back end from the compiled rule: what the engine will do. */
  description: string;
  macro_category: string | null;
  submacro_category: string | null;
  /** The sub-macro is computed row by row (`'Fees - ' & [Section]`). */
  submacro_computed: boolean;
  /** Data columns the formulas read. */
  columns: string[];
}

/** GET …/categorization-rules/{id}/formula: an existing rule as its two formulas. */
export interface RuleFormulaOpened {
  rule_id: number;
  enabled: boolean;
  macro_formula: string | null;
  submacro_formula: string | null;
  description: string;
  /** False when no formula can write the rule: the fields are empty, filling them replaces it. */
  editable: boolean;
  reason: string | null;
}

export interface RuleFormulaSaved extends ControlVersionResponse {
  rule_id: number;
}

export interface RuleFormulaColumns {
  /** Columns of the rules, of the last run's data, and the two category columns. */
  columns: string[];
  /** Columns of the last run's data; empty when none can be read. */
  data_columns: string[];
  run_id: string | null;
}

/** POST …/categorization-rules/formula/assist: only the compiler says whether the suggestion is valid. */
export interface RuleFormulaAssistance {
  status: string;
  explanation: string;
  suggested_formula: string | null;
  warnings: string[];
  model: string | null;
}

export interface RuleFormulas {
  macroFormula: string | null;
  submacroFormula: string | null;
  ruleId: number | null;
  lang: FormulaLang;
}

export interface RuleToSave extends RuleFormulas {
  create: boolean;
  enabled: boolean;
  makeChampion: boolean;
}

const blankToNull = (formula: string | null): string | null => (formula && formula.trim() ? formula : null);

/**
 * Categorization rules written as mapping formulas (Rules tab), and the rule changes that start from the
 * version being worked on rather than from the champion (`version` / `baseVersion`; null = the champion).
 */
@Injectable({ providedIn: 'root' })
export class RuleEditorApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  private url(controlId: string, suffix: string): string {
    return `${this.api.base}/controls/${encodeURIComponent(controlId)}/${suffix}`;
  }

  private params(values: Record<string, string | boolean | null>): HttpParams {
    let params = new HttpParams();
    for (const [key, value] of Object.entries(values)) {
      if (value !== null) params = params.set(key, String(value));
    }
    return params;
  }

  rules(controlId: string, version: string | null): Observable<CategorizationRule[]> {
    return this.http.get<CategorizationRule[]>(this.url(controlId, 'categorization-rules'), { params: this.params({ version }) });
  }

  columns(controlId: string, version: string | null): Observable<RuleFormulaColumns> {
    return this.http.get<RuleFormulaColumns>(this.url(controlId, 'categorization-rules/formula/columns'), {
      params: this.params({ version }),
    });
  }

  check(controlId: string, formulas: RuleFormulas): Observable<RuleFormulaCheck> {
    return this.http.post<RuleFormulaCheck>(this.url(controlId, 'categorization-rules/formula/check'), {
      macro_formula: blankToNull(formulas.macroFormula),
      submacro_formula: blankToNull(formulas.submacroFormula),
      rule_id: formulas.ruleId,
      lang: formulas.lang,
    });
  }

  open(controlId: string, ruleId: number, version: string | null, lang: FormulaLang): Observable<RuleFormulaOpened> {
    return this.http.get<RuleFormulaOpened>(this.url(controlId, `categorization-rules/${ruleId}/formula`), {
      params: this.params({ version, lang }),
    });
  }

  save(controlId: string, rule: RuleToSave, baseVersion: string | null): Observable<RuleFormulaSaved> {
    return this.http.post<RuleFormulaSaved>(this.url(controlId, 'categorization-rules/formula'), {
      rule_id: rule.ruleId,
      create: rule.create,
      enabled: rule.enabled,
      macro_formula: blankToNull(rule.macroFormula),
      submacro_formula: blankToNull(rule.submacroFormula),
      make_champion: rule.makeChampion,
      base_version: baseVersion,
      lang: rule.lang,
    });
  }

  assist(controlId: string, dimension: FormulaDimension, formula: string): Observable<RuleFormulaAssistance> {
    return this.http.post<RuleFormulaAssistance>(this.url(controlId, 'categorization-rules/formula/assist'), { dimension, formula });
  }

  toggle(controlId: string, enabledRuleIds: number[], makeChampion: boolean, baseVersion: string | null): Observable<ControlVersionResponse> {
    return this.http.post<ControlVersionResponse>(this.url(controlId, 'toggle-categorization-rules'), {
      enabled_rule_ids: enabledRuleIds,
      make_champion: makeChampion,
      base_version: baseVersion,
    });
  }

  remove(controlId: string, ruleId: number, makeChampion: boolean, baseVersion: string | null): Observable<ControlVersionResponse> {
    return this.http.delete<ControlVersionResponse>(this.url(controlId, `categorization-rules/${ruleId}`), {
      params: this.params({ make_champion: makeChampion, base_version: baseVersion }),
    });
  }

  checkColumns<T>(controlId: string, version: string | null): Observable<T> {
    return this.http.post<T>(this.url(controlId, 'validate-categorization-rules'), {}, { params: this.params({ version }) });
  }
}
