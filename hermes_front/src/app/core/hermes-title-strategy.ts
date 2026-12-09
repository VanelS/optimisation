import { Injectable, inject } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy } from '@angular/router';
import { TranslateService } from '@ngx-translate/core';

/** `<route title (i18n key)> · Hermes`, falling back to `Hermes`. */
@Injectable({ providedIn: 'root' })
export class HermesTitleStrategy extends TitleStrategy {
  private readonly title = inject(Title);
  private readonly translate = inject(TranslateService);

  override updateTitle(snapshot: RouterStateSnapshot): void {
    const key = this.buildTitle(snapshot);
    if (!key) {
      this.title.setTitle('Hermes');
      return;
    }
    this.translate.get(key).subscribe((t: string) => this.title.setTitle(`${t} · Hermes`));
  }
}
