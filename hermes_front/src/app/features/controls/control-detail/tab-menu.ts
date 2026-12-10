import { ChangeDetectionStrategy, Component, ElementRef, computed, input, signal, viewChild } from '@angular/core';
import { RouterLink, UrlTree } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { IconComponent } from '../../../shared/icon.component';

export interface TabMenuItem {
  label: string;
  link: UrlTree;
  current: boolean;
}

let nextId = 0;

/** Tab-bar dropdown (Configuration, Historique): ArrowUp/Down, Home/End, Escape, closes on blur. */
@Component({
  selector: 'hermes-tab-menu',
  imports: [RouterLink, TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(focusout)': 'onFocusOut($event)', '(keydown.escape)': 'closeAndFocus()' },
  template: `
    <button
      #trigger
      type="button"
      class="tab"
      [class.active]="active()"
      aria-haspopup="menu"
      [attr.aria-expanded]="open()"
      [attr.aria-controls]="menuId"
      (click)="open() ? open.set(false) : openAt(0)"
      (keydown.arrowdown)="openAt(0, $event)"
      (keydown.arrowup)="openAt(-1, $event)"
    >
      {{ label() | translate }}
      <hermes-icon name="chevron-down" [size]="12" [class.flip]="open()" />
    </button>
    @if (open()) {
      <ul #menu class="menu" role="menu" [id]="menuId" (keydown)="onMenuKey($event)">
        @for (item of items(); track item.label) {
          <li role="none">
            <a
              role="menuitem"
              [routerLink]="item.link"
              [class.current]="item.current"
              [attr.aria-current]="item.current ? 'page' : null"
              (click)="open.set(false)"
              >{{ item.label | translate }}</a
            >
          </li>
        }
      </ul>
    }
  `,
  styles: `
    :host {
      position: relative;
      display: inline-flex;
    }
    .flip {
      transform: rotate(180deg);
    }
    .menu {
      position: absolute;
      top: calc(100% + 4px);
      left: 0;
      z-index: 50;
      min-width: 180px;
      margin: 0;
      padding: 6px;
      list-style: none;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow-lg);
      animation: fade-in 0.15s both;
    }
    .menu a {
      display: block;
      padding: 8px 10px;
      border-radius: var(--radius-sm);
      color: var(--text);
      font-size: var(--text-sm);
      text-decoration: none;
    }
    .menu a:hover,
    .menu a:focus-visible {
      background: var(--violet-50);
      outline-offset: -2px;
    }
    .menu a.current {
      color: var(--violet-700);
      font-weight: 600;
    }
  `,
})
export class TabMenuComponent {
  readonly label = input.required<string>();
  readonly items = input.required<TabMenuItem[]>();
  protected readonly active = computed(() => this.items().some((i) => i.current));
  protected readonly open = signal(false);
  protected readonly menuId = `tab-menu-${nextId++}`;
  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
  private readonly menu = viewChild<ElementRef<HTMLUListElement>>('menu');

  protected openAt(index: number, event?: Event): void {
    event?.preventDefault();
    this.open.set(true);
    // The menu renders on the next frame.
    requestAnimationFrame(() => this.focusItem(index));
  }

  protected onMenuKey(event: KeyboardEvent): void {
    const links = this.links();
    const current = links.indexOf(document.activeElement as HTMLAnchorElement);
    const moves: Record<string, number> = {
      ArrowDown: current + 1,
      ArrowUp: current - 1,
      Home: 0,
      End: -1,
    };
    if (!(event.key in moves)) return;
    event.preventDefault();
    this.focusItem(moves[event.key]);
  }

  protected closeAndFocus(): void {
    if (!this.open()) return;
    this.open.set(false);
    this.trigger().nativeElement.focus();
  }

  protected onFocusOut(event: FocusEvent): void {
    const next = event.relatedTarget as Node | null;
    if (!next || !(event.currentTarget as HTMLElement).contains(next)) this.open.set(false);
  }

  private links(): HTMLAnchorElement[] {
    return Array.from(this.menu()?.nativeElement.querySelectorAll<HTMLAnchorElement>('a[role="menuitem"]') ?? []);
  }

  private focusItem(index: number): void {
    const links = this.links();
    if (!links.length) return;
    links[(index + links.length) % links.length].focus();
  }
}
