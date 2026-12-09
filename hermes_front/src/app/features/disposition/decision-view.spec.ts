import { AuditEvaluation, RowAuditDetail, buildDecisionView } from './decision-view';

const ev = (over: Partial<AuditEvaluation>): AuditEvaluation => ({
  evaluation_id: 'e',
  etape_id: 's',
  etape_rang: 1,
  etape_type: 'regles',
  strategie: 'rules_1',
  rang: 1,
  dimension: 'macro',
  statut: 'proposee',
  champs_proposes: ['macro'],
  champs_attribues: [],
  ...over,
});

const detail: RowAuditDetail = {
  trace_available: true,
  execution_id: 'R1',
  resultat: {
    row_uid: 'u1',
    statut: 'ok',
    macro_automatique: 'Overheads',
    sous_macro_automatique: 'IT services',
    macro_evaluation_id: 'e1',
    sous_macro_evaluation_id: 'e4',
    macro_origine: 'RULE',
    sous_macro_origine: 'AI',
    macro_etape_id: 'rules',
    sous_macro_etape_id: 'ai',
  },
  evaluations: {
    total: 4,
    limit: 50,
    offset: 0,
    items: [
      ev({ evaluation_id: 'e4', etape_id: 'ai', etape_rang: 3, etape_type: 'ia', dimension: 'sous_macro', sous_macro_proposee: 'IT services', champs_attribues: ['sous_macro'] }),
      ev({ evaluation_id: 'e1', etape_id: 'rules', etape_rang: 1, macro_proposee: 'Overheads', champs_attribues: ['macro'] }),
      ev({ evaluation_id: 'e2', etape_id: 'rules', etape_rang: 1, rang: 2, dimension: 'sous_macro', statut: 'sans_resultat' }),
      ev({ evaluation_id: 'e3', etape_id: 'q1', etape_rang: 2, etape_type: 'historique', dimension: 'sous_macro', statut: 'ambigu' }),
    ],
  },
  preuves_finales: {
    macro: { execution_id: 'R1', row_uid: 'u1', evaluation_id: 'e1', origine: 'RULE', etape_id: 'rules' },
  },
  ligne: { row_uid: 'u1', source: 'synthese_od', feuille_reelle: 'OD', ligne_physique: 412, ordinal_enregistrement: 411, admission: 'admise' },
};

describe('buildDecisionView', () => {
  it('orders stages by rank and groups their evaluations', () => {
    const view = buildDecisionView(detail);
    expect(view.stages.map((s) => s.id)).toEqual(['rules', 'q1', 'ai']);
    expect(view.stages[0].evaluations.map((e) => e.id)).toEqual(['e1', 'e2']);
  });

  it('flags the evaluations that produced the final category', () => {
    const view = buildDecisionView(detail);
    expect(view.stages.map((s) => s.decisive)).toEqual([true, false, true]);
    expect(view.stages[0].evaluations[0]).toMatchObject({ decisive: true, attributed: true, proposed: 'Overheads' });
    expect(view.stages[0].evaluations[1]).toMatchObject({ decisive: false, attributed: false, proposed: null });
  });

  it('exposes the final category per dimension, proofs and the source line', () => {
    const view = buildDecisionView(detail);
    expect(view.status).toBe('ok');
    expect(view.finals).toEqual([
      { dimension: 'macro', value: 'Overheads', origin: 'RULE', stageId: 'rules' },
      { dimension: 'sous_macro', value: 'IT services', origin: 'AI', stageId: 'ai' },
    ]);
    expect(view.proofs).toEqual([
      { dimension: 'macro', evaluationId: 'e1', origin: 'RULE', stageId: 'rules', provenanceRef: null },
    ]);
    expect(view.line).toMatchObject({ source: 'synthese_od', sheet: 'OD', physicalLine: 412 });
    expect(view.page).toEqual({ total: 4, offset: 0, limit: 50 });
  });

  it('degrades to an empty view when no trace was recorded', () => {
    const view = buildDecisionView({ trace_available: false });
    expect(view).toMatchObject({ traceAvailable: false, status: null, finals: [], stages: [], proofs: [], line: null });
    expect(buildDecisionView(null).traceAvailable).toBe(false);
  });
});
