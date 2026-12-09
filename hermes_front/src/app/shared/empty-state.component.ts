import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent, IconName } from './icon.component';

/** Centered empty message; projected content is rendered below (actions, links). */
@Component({
  selector: 'hermes-empty-state',
  imports: [IconComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (icon()) {
      <hermes-icon [name]="icon()!" [size]="22" class="ico" />
    }
    @if (title()) {
      <p class="title">{{ title() | translate }}</p>
    }
    @if (message()) {
      <p class="msg">{{ message() | translate }}</p>
    }
    <ng-content />
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
      padding: 40px 24px;
      text-align: center;
      color: var(--muted);
    }
    .ico {
      color: var(--violet-500);
    }
    .title {
      margin: 0;
      color: var(--ink);
      font-weight: 500;
    }
    .msg {
      margin: 0;
      font-size: var(--text-sm);
      font-style: italic;
    }
  `,
})
export class EmptyStateComponent {
  readonly icon = input<IconName | null>(null);
  readonly title = input('');
  readonly message = input('');
}
