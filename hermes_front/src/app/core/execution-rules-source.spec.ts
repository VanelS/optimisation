import {
  MAPPING_SOURCE,
  RULES_SOURCE_CONTROL_ID,
  executionSourceNames,
  executionSources,
  rulesSourceParam,
} from './execution-rules-source';

describe('execution-rules-source', () => {
  const names = ['synthese_od', MAPPING_SOURCE];
  const files = { synthese_od: 'od.csv', [MAPPING_SOURCE]: 'mapping.xlsx' };

  it('drops the mapping source only for inline rules on the categorization control', () => {
    expect(executionSourceNames(RULES_SOURCE_CONTROL_ID, names, 'inline')).toEqual(['synthese_od']);
    expect(executionSourceNames(RULES_SOURCE_CONTROL_ID, names, 'mapping')).toEqual(names);
    expect(executionSourceNames(RULES_SOURCE_CONTROL_ID, names, null)).toEqual(names);
    expect(executionSourceNames('other_control', names, 'inline')).toEqual(names);
  });

  it('filters the sources body the same way without mutating it', () => {
    expect(executionSources(RULES_SOURCE_CONTROL_ID, files, 'inline')).toEqual({ synthese_od: 'od.csv' });
    expect(executionSources(RULES_SOURCE_CONTROL_ID, files, 'mapping')).toEqual(files);
    expect(files).toHaveProperty(MAPPING_SOURCE);
  });

  it('sends rules_source only for the categorization control', () => {
    expect(rulesSourceParam(RULES_SOURCE_CONTROL_ID, 'inline')).toBe('inline');
    expect(rulesSourceParam('section_setting', 'inline')).toBeUndefined();
  });
});
