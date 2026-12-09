import { TAB_ROUTE_MAP, TAB_SEGMENT, resolveTab } from './tabs';

describe('resolveTab', () => {
  it('maps French and English segments case-insensitively', () => {
    expect(resolveTab('synthese').tab).toBe('main');
    expect(resolveTab('RESULTATS').tab).toBe('results');
    expect(resolveTab('jugements').tab).toBe('dispositions');
    expect(resolveTab('Pieces').tab).toBe('evidence');
    expect(resolveTab('history').tab).toBe('history');
  });

  it('defaults to main for unknown or missing segments', () => {
    expect(resolveTab('nope').tab).toBe('main');
    expect(resolveTab(null).tab).toBe('main');
  });

  it('lets a valid ?tab= win over the segment', () => {
    expect(resolveTab('synthese', 'versions').tab).toBe('versions');
    expect(resolveTab('regles', 'bogus').tab).toBe('rules');
  });

  it('resolves the action aliases', () => {
    expect(resolveTab('run')).toEqual({ tab: 'main', launch: true, assistant: false, anchor: null });
    expect(resolveTab('control-space').anchor).toBe('control-space');
    expect(resolveTab('ia-assistant')).toMatchObject({ tab: 'results', assistant: true });
  });

  it('writes canonical segments that map back to the same tab', () => {
    for (const [tab, segment] of Object.entries(TAB_SEGMENT)) expect(TAB_ROUTE_MAP[segment]).toBe(tab);
  });
});
