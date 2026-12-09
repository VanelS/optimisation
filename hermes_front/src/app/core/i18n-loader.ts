import { HttpBackend, HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { TranslateLoader, TranslationObject, mergeDeep } from '@ngx-translate/core';
import { Observable, catchError, forkJoin, map, of } from 'rxjs';

/** One file per area: public/i18n/<lang>/<area>.json. Add an area here when you add its files. */
export const I18N_AREAS = [
  'core',
  'dashboard',
  'controls',
  'planning',
  'executions',
  'evaluations',
  'audit',
  'analytics',
  'wizard',
  'loader',
  'admin',
  'assistant',
] as const;

/** Merges every area file for a language. Bypasses interceptors (static files, no session). */
@Injectable()
export class AreaTranslateLoader implements TranslateLoader {
  private readonly http = new HttpClient(inject(HttpBackend));

  getTranslation(lang: string): Observable<TranslationObject> {
    return forkJoin(
      I18N_AREAS.map((area) =>
        this.http
          .get<TranslationObject>(`/i18n/${lang}/${area}.json`)
          .pipe(catchError(() => of({} as TranslationObject))),
      ),
    ).pipe(map((parts) => parts.reduce((acc, p) => mergeDeep(acc, p) as TranslationObject, {})));
  }
}
