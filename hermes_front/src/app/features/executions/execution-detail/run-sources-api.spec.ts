import { runSourceUrl, shortSha } from './run-sources-api';

describe('run sources', () => {
  it('builds the download address, names encoded', () => {
    expect(runSourceUrl('/api', '01RUN', 'synthese od')).toBe(
      '/api/executions/01RUN/sources/synthese%20od',
    );
  });

  it('shortens a fingerprint, or says there is none', () => {
    expect(shortSha('a'.repeat(64))).toBe('aaaaaaaaaaaa');
    expect(shortSha(null)).toBe('—');
  });
});
