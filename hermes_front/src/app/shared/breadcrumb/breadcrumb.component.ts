import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { BreadcrumbService } from './breadcrumb.service';

@Component({
  selector: 'app-breadcrumb',
  imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<nav [attr.aria-label]="'TOPBAR.BREADCRUMB' | translate">
    <ol>
      @for (c of service.crumbs(); track $index; let last = $last) {
        <li [class.current]="last">
          @if (c.url && !last) {
            <a [routerLink]="c.url">{{ c.raw ? c.label : (c.label | translate) }}</a>
          } @else {
            <span [attr.aria-current]="last ? 'page' : null">{{ c.raw ? c.label : (c.label | translate) }}</span>
          }
        </li>
      }
    </ol>
  </nav>`,
  styles: `
    ol {
      display: flex;
      align-items: center;
      gap: 6px;
      margin: 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-xs);
      color: var(--muted);
      min-width: 0;
    }
    li {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    li + li::before {
      content: '›';
      margin-right: 6px;
      color: var(--violet-300);
    }
    a {
      color: var(--muted);
    }
    a:hover {
      color: var(--violet-700);
    }
    .current {
      color: var(--ink);
      font-weight: 600;
    }
  `,
})
export class BreadcrumbComponent {
  protected readonly service = inject(BreadcrumbService);
}
