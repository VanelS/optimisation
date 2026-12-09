import { Directive, TemplateRef, ViewContainerRef, effect, inject, input } from '@angular/core';
import { Role } from '../core/models';
import { AuthService } from '../services/auth.service';

/** `*hasRole="['manager','admin']"` — presentation only; the server stays the authority. */
@Directive({ selector: '[hasRole]' })
export class HasRoleDirective {
  readonly hasRole = input.required<readonly Role[]>();
  private readonly auth = inject(AuthService);
  private readonly tpl = inject(TemplateRef);
  private readonly vcr = inject(ViewContainerRef);
  private shown = false;

  constructor() {
    effect(() => {
      const show = this.hasRole().includes(this.auth.role());
      if (show && !this.shown) this.vcr.createEmbeddedView(this.tpl);
      if (!show && this.shown) this.vcr.clear();
      this.shown = show;
    });
  }
}
