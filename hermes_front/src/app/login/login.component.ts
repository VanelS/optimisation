import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { Authenticate } from '../services/authenticate';
import { HermesMarkComponent } from '../shared/hermes-mark.component';
import { IconComponent } from '../shared/icon.component';
import { LanguageSwitcherComponent } from '../shared/language-switcher.component';
import { ParticleFieldComponent } from '../shared/particle-field/particle-field.component';

@Component({
  selector: 'app-login',
  imports: [
    TranslatePipe,
    HermesMarkComponent,
    IconComponent,
    LanguageSwitcherComponent,
    ParticleFieldComponent,
  ],
  templateUrl: './login.component.html',
  styleUrl: './login.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // Back/forward cache restores the page as it was left: re-enable the button.
  host: { '(window:pageshow)': 'loading.set(false)' },
})
export class LoginComponent {
  private readonly auth = inject(Authenticate);
  protected readonly unauthorized =
    inject(ActivatedRoute).snapshot.queryParamMap.get('error') === 'unauthorized';
  protected readonly loading = signal(false);
  private timer?: ReturnType<typeof setTimeout>;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
  }

  onSso(): void {
    if (this.loading()) return;
    this.loading.set(true);
    this.timer = setTimeout(() => this.auth.login(), 200);
  }
}
