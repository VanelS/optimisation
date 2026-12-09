import { A11yModule } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { SessionCoordinator } from '../../services/session-coordinator';
import { HermesMarkComponent } from '../hermes-mark.component';
import { IconComponent } from '../icon.component';
import { SpinnerComponent } from '../spinner.component';

/** mm:ss, rounded up so the countdown never shows 00:00 while time is left. */
export function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

/** Idle warning (modal) and locked session (full screen). Renders nothing while authenticated. */
@Component({
  selector: 'app-session-lock-overlay',
  imports: [A11yModule, TranslatePipe, HermesMarkComponent, IconComponent, SpinnerComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './session-lock-overlay.component.html',
  styleUrl: './session-lock-overlay.component.scss',
})
export class SessionLockOverlayComponent {
  protected readonly session = inject(SessionCoordinator);
  protected readonly countdown = computed(() => formatCountdown(this.session.remainingMs()));

  protected onWarningKey(e: KeyboardEvent): void {
    // Escape acknowledges the warning: the user is present, so keep the session.
    if (e.key === 'Escape') this.session.stayConnected();
  }
}
