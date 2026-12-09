import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';

export const LANG_KEY = 'hermes-lang';

@Component({
  selector: 'app-language-switcher',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="switch" role="group" aria-label="Language">
    <button type="button" [class.active]="lang() === 'fr'" [attr.aria-pressed]="lang() === 'fr'" (click)="use('fr')" lang="fr">
      <svg viewBox="0 0 3 2" width="16" height="11" aria-hidden="true"><rect width="1" height="2" fill="#0055A4" /><rect x="1" width="1" height="2" fill="#fff" /><rect x="2" width="1" height="2" fill="#EF4135" /></svg>
      FR
    </button>
    <button type="button" [class.active]="lang() === 'en'" [attr.aria-pressed]="lang() === 'en'" (click)="use('en')" lang="en">
      <svg viewBox="0 0 60 30" width="16" height="11" aria-hidden="true"><clipPath id="uk-t"><path d="M30 15h30v15zv15H0zH0V0zV0h30z" /></clipPath><path d="M0 0v30h60V0z" fill="#012169" /><path d="M0 0l60 30m0-30L0 30" stroke="#fff" stroke-width="6" /><path d="M0 0l60 30m0-30L0 30" clip-path="url(#uk-t)" stroke="#C8102E" stroke-width="4" /><path d="M30 0v30M0 15h60" stroke="#fff" stroke-width="10" /><path d="M30 0v30M0 15h60" stroke="#C8102E" stroke-width="6" /></svg>
      EN
    </button>
  </div>`,
  styles: `
    .switch {
      display: inline-flex;
      gap: 2px;
      padding: 3px;
      border-radius: var(--radius);
      background: rgba(255, 255, 255, 0.7);
      border: 1px solid var(--border);
    }
    button {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 26px;
      padding: 0 9px;
      border: none;
      border-radius: 7px;
      background: transparent;
      color: var(--muted);
      font: 600 11px / 1 var(--font-body);
      cursor: pointer;
    }
    button.active {
      background: var(--grad-deep);
      color: #fff;
    }
    svg {
      border-radius: 2px;
    }
  `,
})
export class LanguageSwitcherComponent {
  private readonly translate = inject(TranslateService);
  protected readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang(),
  });

  use(lang: 'fr' | 'en'): void {
    this.translate.use(lang);
    localStorage.setItem(LANG_KEY, lang);
    document.documentElement.lang = lang;
  }
}
