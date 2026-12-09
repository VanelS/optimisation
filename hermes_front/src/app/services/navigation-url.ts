const KEY = 'hermes-return-url';

/** Only same-app paths: one leading slash, no protocol-relative `//`, no scheme. */
export function isInternalUrl(url: string | null | undefined): url is string {
  return (
    typeof url === 'string' &&
    url.startsWith('/') &&
    !url.startsWith('//') &&
    !url.includes('://') &&
    !url.includes('\\')
  );
}

export function saveReturnUrl(url: string): void {
  if (isInternalUrl(url) && !url.startsWith('/login') && !url.startsWith('/sso')) {
    sessionStorage.setItem(KEY, url);
  }
}

export function getReturnUrl(): string {
  const url = sessionStorage.getItem(KEY);
  return isInternalUrl(url) ? url : '/';
}

export function clearReturnUrl(): void {
  sessionStorage.removeItem(KEY);
}
