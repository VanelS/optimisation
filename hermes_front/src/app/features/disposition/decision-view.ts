/**
 * Evidence dossier of one judged row (GET /executions/{runId}/rows/{identityKey}/audit-detail).
 * The back end has no such route yet; the shape mirrors `audit_parcours_ligne`
 * (hermes_back/app/services/audit_queries.py) plus the row context (identity_key, rule_name).
 */
export interface AuditPage<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface AuditLine {
  row_uid: string;
  source: string;
  role?: string | null;
  feuille_reelle?: string | null;
  ordinal_enregistrement?: number | null;
  ligne_physique?: number | null;
  cle_metier_hash?: string | null;
  admission?: string | null;
  [key: string]: unknown;
}

export interface AuditResult {
  row_uid: string;
  statut: string;
  macro_automatique?: string | null;
  sous_macro_automatique?: string | null;
  macro_evaluation_id?: string | null;
  sous_macro_evaluation_id?: string | null;
  macro_origine?: string | null;
  sous_macro_origine?: string | null;
  macro_etape_id?: string | null;
  sous_macro_etape_id?: string | null;
  [key: string]: unknown;
}

export interface AuditEvaluation {
  evaluation_id: string;
  row_uid?: string;
  etape_id: string;
  etape_rang: number;
  etape_type: string;
  strategie: string;
  rang: number;
  dimension: string;
  statut: string;
  champs_proposes: string[];
  champs_attribues: string[];
  macro_proposee?: string | null;
  sous_macro_proposee?: string | null;
  attribution_effective?: boolean;
  preuve?: Record<string, unknown> | null;
}

export interface FinalProof {
  execution_id: string;
  row_uid: string;
  evaluation_id?: string | null;
  origine?: string | null;
  etape_id?: string | null;
  provenance_ref?: string | null;
  assignment_id?: string | null;
  artifact_id?: string | null;
}

export interface AuditLink {
  lien_id: string;
  etape_id: string;
  dimension: string;
  row_uid_source: string;
  row_uid_cible: string;
  role_ligne: string;
  [key: string]: unknown;
}

export interface RowAuditDetail {
  trace_available: boolean;
  execution_id?: string;
  identity_key?: string;
  rule_name?: string | null;
  ligne?: AuditLine | null;
  resultat?: AuditResult | null;
  preuves_finales?: Record<string, FinalProof>;
  evaluations?: AuditPage<AuditEvaluation>;
  liens?: AuditPage<AuditLink>;
}

export const DIMENSIONS = ['macro', 'sous_macro'] as const;

export interface StageEvaluation {
  id: string;
  dimension: string;
  status: string;
  proposed: string | null;
  attributed: boolean;
  decisive: boolean;
  proof: Record<string, unknown> | null;
}

export interface DecisionStage {
  id: string;
  rank: number;
  type: string;
  strategy: string;
  decisive: boolean;
  evaluations: StageEvaluation[];
}

export interface FinalCategory {
  dimension: string;
  value: string | null;
  origin: string | null;
  stageId: string | null;
}

export interface ProofView {
  dimension: string;
  evaluationId: string | null;
  origin: string | null;
  stageId: string | null;
  provenanceRef: string | null;
}

export interface DecisionView {
  traceAvailable: boolean;
  status: string | null;
  finals: FinalCategory[];
  stages: DecisionStage[];
  proofs: ProofView[];
  line: {
    source: string;
    sheet: string | null;
    physicalLine: number | null;
    ordinal: number | null;
    admission: string | null;
    businessKeyHash: string | null;
  } | null;
  page: { total: number; offset: number; limit: number };
  links: AuditLink[];
}

const str = (v: unknown): string | null => (typeof v === 'string' && v !== '' ? v : null);

/** Builds the decision view from the recorded dossier: final category, ordered stages, proofs. */
export function buildDecisionView(detail: RowAuditDetail | null | undefined): DecisionView {
  const result = detail?.resultat ?? null;
  const items = detail?.evaluations?.items ?? [];
  const decisiveIds = new Set(
    DIMENSIONS.map((d) => str(result?.[`${d}_evaluation_id`])).filter((v): v is string => v !== null),
  );

  const byStage = new Map<string, DecisionStage>();
  for (const ev of [...items].sort((a, b) => a.etape_rang - b.etape_rang || a.rang - b.rang)) {
    let stage = byStage.get(ev.etape_id);
    if (!stage) {
      stage = { id: ev.etape_id, rank: ev.etape_rang, type: ev.etape_type, strategy: ev.strategie, decisive: false, evaluations: [] };
      byStage.set(ev.etape_id, stage);
    }
    const decisive = decisiveIds.has(ev.evaluation_id);
    stage.decisive ||= decisive;
    stage.evaluations.push({
      id: ev.evaluation_id,
      dimension: ev.dimension,
      status: ev.statut,
      proposed: str(ev.dimension === 'macro' ? ev.macro_proposee : ev.sous_macro_proposee),
      attributed: ev.attribution_effective ?? ev.champs_attribues.length > 0,
      decisive,
      proof: ev.preuve ?? null,
    });
  }

  const proofs = detail?.preuves_finales ?? {};
  const line = detail?.ligne;
  return {
    traceAvailable: !!detail?.trace_available,
    status: str(result?.statut),
    finals: result
      ? DIMENSIONS.map((d) => ({
          dimension: d,
          value: str(result[`${d}_automatique`]),
          origin: str(result[`${d}_origine`]),
          stageId: str(result[`${d}_etape_id`]),
        }))
      : [],
    stages: [...byStage.values()],
    proofs: Object.entries(proofs).map(([dimension, p]) => ({
      dimension,
      evaluationId: p.evaluation_id ?? null,
      origin: p.origine ?? null,
      stageId: p.etape_id ?? null,
      provenanceRef: p.provenance_ref ?? null,
    })),
    line: line
      ? {
          source: line.source,
          sheet: line.feuille_reelle ?? null,
          physicalLine: line.ligne_physique ?? null,
          ordinal: line.ordinal_enregistrement ?? null,
          admission: line.admission ?? null,
          businessKeyHash: line.cle_metier_hash ?? null,
        }
      : null,
    page: {
      total: detail?.evaluations?.total ?? 0,
      offset: detail?.evaluations?.offset ?? 0,
      limit: detail?.evaluations?.limit ?? items.length,
    },
    links: detail?.liens?.items ?? [],
  };
}
