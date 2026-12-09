import { HttpErrorResponse } from '@angular/common/http';

/**
 * Back-end `detail` when it is readable text (409/422), else null. Callers store
 * `errorDetail(e) ?? 'SOME.I18N_KEY'` and render it with the translate pipe (unknown text passes through).
 */
export function errorDetail(e: HttpErrorResponse): string | null {
  const detail = (e.error as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
    return (detail as { message: string }).message;
  }
  return null;
}
