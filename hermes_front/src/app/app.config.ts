import { provideHttpClient, withFetch, withInterceptors } from '@angular/common/http';
import { ApplicationConfig, provideBrowserGlobalErrorListeners, provideZonelessChangeDetection } from '@angular/core';
import { TitleStrategy, provideRouter, withComponentInputBinding, withInMemoryScrolling } from '@angular/router';
import { provideTranslateLoader, provideTranslateService } from '@ngx-translate/core';
import { routes } from './app.routes';
import { credentialsInterceptor } from './core/credentials.interceptor';
import { HermesTitleStrategy } from './core/hermes-title-strategy';
import { AreaTranslateLoader } from './core/i18n-loader';
import { mockInterceptor } from './core/mock/mock.interceptor';
import { sessionInterceptor } from './core/session-interceptor';
import { LANG_KEY } from './shared/language-switcher.component';

const stored = typeof localStorage !== 'undefined' ? localStorage.getItem(LANG_KEY) : null;
const lang = stored === 'fr' || stored === 'en' ? stored : 'en';
if (typeof document !== 'undefined') document.documentElement.lang = lang;

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideZonelessChangeDetection(),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'enabled', anchorScrolling: 'enabled' }),
    ),
    { provide: TitleStrategy, useClass: HermesTitleStrategy },
    // mockInterceptor is last: it answers instead of the network only when window.env.mock is true.
    provideHttpClient(withFetch(), withInterceptors([credentialsInterceptor, sessionInterceptor, mockInterceptor])),
    provideTranslateService({ loader: provideTranslateLoader(AreaTranslateLoader), fallbackLang: 'en', lang }),
  ],
};
