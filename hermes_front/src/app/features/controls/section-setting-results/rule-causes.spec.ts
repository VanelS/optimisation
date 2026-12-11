import { ruleCauses } from './rule-causes';

describe('ruleCauses', () => {
  it('names the cause of each manager message', () => {
    expect(ruleCauses('Unit Manager has to be set (placeholder or empty)')[0].cause).toBe('MGR_MISSING');
    expect(ruleCauses('Section Manager not found in RPG FDI listing')[0].cause).toBe('MGR_NOT_FOUND');
    expect(ruleCauses('Unit Manager is out and must be replaced (statut=0)')[0].cause).toBe('MGR_OUT');
    expect(ruleCauses('Unit Manager has unexpected status (2)')[0].cause).toBe('MGR_BAD_STATUS');
  });

  it('splits a financing message that carries several causes', () => {
    const detail =
      'Tick not coherent according the service assigned; Tick financing not coherent with financing synthesis (business empty)';
    expect(ruleCauses(detail).map((c) => c.cause)).toEqual(['FIN_SERVICE', 'FIN_SYNTHESIS']);
    expect(ruleCauses('Tick not coherent according the Business Unit 3 (expected False)')[0].cause).toBe('FIN_BU3_UNTICKED');
  });

  it('keeps an unknown message as it is', () => {
    expect(ruleCauses('Sous-sections incohérentes')).toEqual([{ part: 'Sous-sections incohérentes', cause: null }]);
    expect(ruleCauses('')).toEqual([]);
  });
});
