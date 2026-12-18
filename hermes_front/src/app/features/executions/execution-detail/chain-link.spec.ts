import { chainLink } from './chain-link';

describe('chainLink', () => {
  it('shows the categorization launched after the OD', () => {
    expect(chainLink({ chain: { status: 'launched', run_id: '01CAT' } })).toEqual({ kind: 'launched', runId: '01CAT', error: null });
  });

  it('shows why the categorization was not launched', () => {
    expect(chainLink({ chain: { status: 'refused', error: 'Fichiers supprimés' } })).toEqual({
      kind: 'refused',
      runId: null,
      error: 'Fichiers supprimés',
    });
  });

  it.each(['pending', 'launching', 'skipped'])('reads the %s state', (status) => {
    expect(chainLink({ chain: { status } })?.kind).toBe(status === 'launching' ? 'pending' : status);
  });

  it('shows the OD run a categorization took its synthesis from', () => {
    expect(chainLink({ chained_from: { run_id: '01OD', sha256: 'ab' } })).toEqual({ kind: 'from_od', runId: '01OD', error: null });
  });

  it('is absent without a chain', () => {
    expect(chainLink(null)).toBeNull();
    expect(chainLink({ chain: 'x' })).toBeNull();
    expect(chainLink({ chain: { status: 'weird' } })).toBeNull();
  });
});
