import { JudgeRule } from './control-definition';
import { Translate, describeCondition, describeRule, ruleCondition, ruleText, writtenDescription } from './rule-text';

/** Same templates as public/i18n/{fr,en}/controls.json → CONTROLS.RULE_TEXT. */
const FR: Record<string, string> = {
  LEAD_KO: 'Signale une anomalie quand {{conditions}}.',
  LEAD_PENDING: 'Met en observation les lignes où {{conditions}}.',
  JOIN_ALL: ' et ',
  JOIN_ANY: ' ou ',
  NONE_OF: 'aucune de ces conditions n’est vraie : {{list}}',
  NONE_SEP: ' ; ',
  LIST_SEP: ', ',
  QUOTE: '« {{value}} »',
  TRUE: 'vrai',
  'OP.EQ': '{{column}} vaut {{value}}',
  'OP.NE': '{{column}} est différent de {{value}}',
  'OP.GT': '{{column}} est supérieur à {{value}}',
  'OP.IN': '{{column}} vaut l’une des valeurs {{value}}',
  'OP.IS_NULL': '{{column}} est vide',
  'OP.BETWEEN_EXCLUSIVE': '{{column}} est strictement compris entre {{low}} et {{high}}',
  'OP.COL_EQ': '{{column}} est égal à {{other}}',
  'OP.UNKNOWN': '{{column}} {{op}} {{value}}',
};
const EN: Record<string, string> = {
  LEAD_KO: 'Flags an anomaly when {{conditions}}.',
  JOIN_ALL: ' and ',
  QUOTE: '"{{value}}"',
  'OP.NE': '{{column}} is not {{value}}',
  'OP.IS_NULL': '{{column}} is empty',
};

const translator =
  (dict: Record<string, string>): Translate =>
  (key, params = {}) => {
    const template = dict[key.replace('CONTROLS.RULE_TEXT.', '')];
    if (template === undefined) throw new Error(`missing template ${key}`);
    return template.replace(/{{(\w+)}}/g, (_, name: string) => String(params[name]));
  };
const fr = translator(FR);
const en = translator(EN);

const rule = (over: Partial<JudgeRule>): JudgeRule => ({ name: 'r', status: 'ko', ...over });

describe('writtenDescription', () => {
  it('takes a plain string, else the UI language, else the other language', () => {
    expect(writtenDescription('Section non traitée', 'en')).toBe('Section non traitée');
    expect(writtenDescription({ fr: 'Section non traitée', en: 'Section not treated' }, 'en')).toBe('Section not treated');
    expect(writtenDescription({ fr: 'Section non traitée' }, 'en')).toBe('Section non traitée');
    expect(writtenDescription({ fr: '  ', en: null }, 'fr')).toBeNull();
    expect(writtenDescription(null, 'fr')).toBeNull();
  });
});

describe('describeRule', () => {
  it('writes one condition in French and in English', () => {
    const r = rule({ all_of: [{ column: 'Section_T_NT', op: 'ne', value: 'T' }] });
    expect(describeRule(r, fr)).toBe('Signale une anomalie quand Section_T_NT est différent de « T ».');
    expect(describeRule(r, en)).toBe('Flags an anomaly when Section_T_NT is not "T".');
  });

  it('joins all_of with "et" and any_of with "ou"', () => {
    const all = rule({ all_of: [{ column: 'fx_rate', op: 'is_null' }, { column: 'amount', op: 'gt', value: 1000 }] });
    expect(describeRule(all, fr)).toBe('Signale une anomalie quand fx_rate est vide et amount est supérieur à 1000.');
    const any = rule({ status: 'pending', any_of: [{ column: 'PCI', op: 'eq', value: 'Missing' }, { column: 'active', op: 'eq', value: true }] });
    expect(describeRule(any, fr)).toBe('Met en observation les lignes où PCI vaut « Missing » ou active vaut vrai.');
  });

  it('writes none_of as "aucune de ces conditions n’est vraie"', () => {
    const none = rule({ none_of: [{ column: 'tick', op: 'in', value: ['Y', 'N'] }, { column: 'tick', op: 'is_null' }] });
    expect(describeRule(none, fr)).toBe(
      'Signale une anomalie quand aucune de ces conditions n’est vraie : tick vaut l’une des valeurs « Y », « N » ; tick est vide.',
    );
  });

  it('compares two columns, ranges and unknown operators', () => {
    expect(describeCondition({ column: 'Validator_ID', op: 'col_eq', other_column: 'Operator_ID' }, fr)).toBe(
      'Validator_ID est égal à Operator_ID',
    );
    expect(describeCondition({ column: 'Validator_ID', op: 'eq', other_column: 'Operator_ID' }, fr)).toBe('Validator_ID est égal à Operator_ID');
    expect(describeCondition({ column: 'FX_Rate', op: 'between_exclusive', value: [0, 0.0001] }, fr)).toBe(
      'FX_Rate est strictement compris entre 0 et 0.0001',
    );
    expect(describeCondition({ column: 'x', op: 'ends_with', value: 'Z' }, fr)).toBe('x ends_with « Z »');
  });

  it('returns nothing for a rule without conditions', () => {
    expect(describeRule(rule({}), fr)).toBe('');
  });
});

describe('ruleText', () => {
  const r = rule({ all_of: [{ column: 'BU', op: 'is_null' }] });
  it('prefers the written description of the rule, then the one of the summary', () => {
    expect(ruleText({ ...r, description: { fr: 'BU manquante', en: 'BU missing' } }, null, 'en', en)).toBe('BU missing');
    expect(ruleText(r, { fr: 'BU manquante' }, 'fr', fr)).toBe('BU manquante');
  });
  it('falls back on the sentence built from the conditions, or nothing without a rule', () => {
    expect(ruleText(r, null, 'en', en)).toBe('Flags an anomaly when BU is empty.');
    expect(ruleText(null, null, 'fr', fr)).toBeNull();
  });
});

describe('ruleCondition', () => {
  it('gives the trigger in words, without the lead', () => {
    const any = rule({ any_of: [{ column: 'Validator_ID', op: 'col_eq', other_column: 'Operator_ID' }, { column: 'Validator_ID', op: 'is_null' }] });
    expect(ruleCondition(any, fr)).toBe('Validator_ID est égal à Operator_ID ou Validator_ID est vide');
    expect(ruleCondition(rule({ all_of: [{ column: 'Section_T_NT', op: 'ne', value: 'T' }] }), en)).toBe('Section_T_NT is not "T"');
  });
  it('is null without a rule or without conditions', () => {
    expect(ruleCondition(null, fr)).toBeNull();
    expect(ruleCondition(rule({}), fr)).toBeNull();
  });
});
