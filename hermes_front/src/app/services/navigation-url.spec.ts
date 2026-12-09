import { getReturnUrl, isInternalUrl, saveReturnUrl } from './navigation-url';

describe('navigation-url', () => {
  it('accepts only same-app paths', () => {
    expect(isInternalUrl('/controls/x')).toBe(true);
    expect(isInternalUrl('//evil.com')).toBe(false);
    expect(isInternalUrl('https://evil.com')).toBe(false);
    expect(isInternalUrl('/\\evil.com')).toBe(false);
    expect(isInternalUrl('controls')).toBe(false);
    expect(isInternalUrl(null)).toBe(false);
  });

  it('never returns an external url', () => {
    sessionStorage.setItem('hermes-return-url', 'https://evil.com');
    expect(getReturnUrl()).toBe('/');
    saveReturnUrl('/executions');
    expect(getReturnUrl()).toBe('/executions');
  });
});
