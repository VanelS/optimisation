import { ControlSummary } from '../../../../core/models';
import { CHAIN_SOURCE_CONTROL, chainReady, chainRequest, chainSourceNames, offersChain } from './od-chain';

const categorization = {
  control_id: 'manual_entries_categorization',
  champion: 'v012',
  versions: ['v011', 'v012'],
  source_names: ['synthese_od', 'mapping_categorization', 'synthese_od_q1'],
  optional_source_names: ['synthese_od_q1'],
} as unknown as ControlSummary;

describe('OD → categorization chain', () => {
  it('is offered on the OD launch only', () => {
    expect(offersChain(CHAIN_SOURCE_CONTROL)).toBe(true);
    expect(offersChain('manual_entries_categorization')).toBe(false);
  });

  it('asks for the categorization sources except the OD synthesis and the mapping', () => {
    expect(chainSourceNames(categorization)).toEqual([{ name: 'synthese_od_q1', required: false }]);
  });

  it('is ready once every required source has a valid file', () => {
    const required = { ...categorization, optional_source_names: [] } as unknown as ControlSummary;
    expect(chainReady(required, {})).toBe(false);
    expect(chainReady(required, { synthese_od_q1: 'q1.xlsx' })).toBe(true);
    expect(chainReady(categorization, {})).toBe(true);
  });

  it('builds the request with the champion version and only the ready files', () => {
    expect(chainRequest(categorization, { synthese_od_q1: 'q1.xlsx' })).toEqual({
      control_id: 'manual_entries_categorization',
      version: 'v012',
      sources: { synthese_od_q1: 'q1.xlsx' },
    });
  });
});
