import {
  DRAFT_STORAGE_QUOTA_EXCEEDED,
  EncryptedDraftStore,
  isLiveEnvelope,
  toStoreError,
} from './encrypted-draft-store';

describe('EncryptedDraftStore', () => {
  const now = Date.parse('2026-12-09T12:00:00Z');

  it('treats expired or unparseable envelopes as dead', () => {
    expect(isLiveEnvelope({ expires_at: '2026-12-10T00:00:00+00:00' }, now)).toBe(true);
    expect(isLiveEnvelope({ expires_at: '2026-12-09T12:00:00Z' }, now)).toBe(false);
    expect(isLiveEnvelope({ expires_at: 'not a date' }, now)).toBe(false);
  });

  it('rethrows quota errors as DRAFT_STORAGE_QUOTA_EXCEEDED', () => {
    const quota = new DOMException('full', 'QuotaExceededError');
    expect((toStoreError(quota) as Error).message).toBe(DRAFT_STORAGE_QUOTA_EXCEEDED);
    const other = new DOMException('nope', 'InvalidStateError');
    expect(toStoreError(other)).toBe(other);
  });

  it('rejects (never throws synchronously) when IndexedDB is unavailable', async () => {
    vi.stubGlobal('indexedDB', undefined);
    try {
      await expect(new EncryptedDraftStore().list()).rejects.toThrow('IndexedDB unavailable');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
