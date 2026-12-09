import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** Hermes winged-helmet mark, drawn inline (no image asset). */
@Component({
  selector: 'app-hermes-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg
    viewBox="0 0 64 40"
    [attr.width]="size()"
    [attr.height]="size() * 0.625"
    role="img"
    aria-label="Hermes"
  >
    <path
      d="M40 20 C46 12 54 8 62 5 C59 9 57 11 53 13.5 C57 13 60 12.5 62.5 12.5 C59 16 55 18 50 19 C53.5 19.2 56.5 19.6 58.5 20.5 C53 23.5 47 24.5 41.5 24"
      fill="#eafaff"
      stroke="#19b6d6"
      stroke-width="2.2"
      stroke-linejoin="round"
      stroke-linecap="round"
    />
    <path
      d="M8 27 C8 16 17 9 28 9 C35.5 9 41 12.5 43.5 18"
      fill="none"
      stroke="#1b2140"
      stroke-width="2.6"
      stroke-linecap="round"
    />
    <path d="M4 27 C16 33.5 34 33 46 24" fill="none" stroke="#1b2140" stroke-width="2.6" stroke-linecap="round" />
    <path d="M11 24.5 C20 27.5 31 27 39.5 21.5" fill="none" stroke="#19b6d6" stroke-width="1.8" stroke-linecap="round" />
    <circle cx="20" cy="19" r="1.3" fill="#1b2140" />
  </svg>`,
  styles: `
    :host {
      display: inline-flex;
      line-height: 0;
    }
  `,
})
export class HermesMarkComponent {
  readonly size = input(36);
}
