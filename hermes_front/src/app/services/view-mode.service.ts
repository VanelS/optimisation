import { Injectable, effect, inject, signal } from '@angular/core';
import { AuthService } from './auth.service';

export type ViewMode = 'controller' | 'manager';
const KEY = 'hermes_view_mode';

/** Controller / manager presentation. Managers and admins can switch; controllers cannot. */
@Injectable({ providedIn: 'root' })
export class ViewModeService {
  private readonly auth = inject(AuthService);
  readonly mode = signal<ViewMode>((localStorage.getItem(KEY) as ViewMode | null) ?? 'controller');

  constructor() {
    effect(() => {
      // A controller can never stay in manager mode (e.g. stale localStorage).
      if (!this.auth.canSwitchView() && this.mode() === 'manager') this.mode.set('controller');
    });
  }

  setMode(mode: ViewMode): void {
    if (mode === 'manager' && !this.auth.canSwitchView()) return;
    this.mode.set(mode);
    localStorage.setItem(KEY, mode);
  }
  toggle(): void {
    this.setMode(this.mode() === 'manager' ? 'controller' : 'manager');
  }
}
