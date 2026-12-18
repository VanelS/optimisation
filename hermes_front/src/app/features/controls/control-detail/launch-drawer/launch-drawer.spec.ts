import { INPUT_LIMITS_MB } from './launch-drawer';

describe('launch drawer input limits', () => {
  it('accepts a 500 MB source file in every format, like POST /inputs', () => {
    expect(Object.keys(INPUT_LIMITS_MB).sort()).toEqual(['.csv', '.dset', '.xlsb', '.xlsm', '.xlsx']);
    for (const limit of Object.values(INPUT_LIMITS_MB)) expect(limit).toBe(500);
  });
});
