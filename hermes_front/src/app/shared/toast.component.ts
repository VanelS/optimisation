import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ToastService } from '../core/toast.service';

@Component({
  selector: '[appToast]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'toast',
    '[attr.role]': "toast.state().ok ? 'status' : 'alert'",
    '[class.visible]': 'toast.state().visible',
    '[class.ok]': 'toast.state().ok',
  },
  template: `{{ toast.state().message }}`,
})
export class ToastComponent {
  protected readonly toast = inject(ToastService);
}
