import { Injectable, inject, signal } from '@angular/core';
import { TranslateService } from '@ngx-translate/core';

export interface ToastState {
  message: string;
  ok: boolean;
  visible: boolean;
}

/** One toast at a time. `message` may be an i18n key or plain text. */
@Injectable({ providedIn: 'root' })
export class ToastService {
  private readonly translate = inject(TranslateService);
  readonly state = signal<ToastState>({ message: '', ok: false, visible: false });
  private timer?: ReturnType<typeof setTimeout>;

  show(message: string, ok = false, params?: Record<string, unknown>): void {
    const text = this.translate.instant(message, params) as string;
    clearTimeout(this.timer);
    this.state.set({ message: text, ok, visible: true });
    this.timer = setTimeout(() => this.state.update((s) => ({ ...s, visible: false })), ok ? 2600 : 6000);
  }
  success(message: string, params?: Record<string, unknown>): void {
    this.show(message, true, params);
  }
  error(message: string, params?: Record<string, unknown>): void {
    this.show(message, false, params);
  }
}
