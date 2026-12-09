import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, model, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';
import { CellRange, CellValue, GridHighlight } from '../models/sources.model';
import { RangeService } from '../services/range.service';

// shortcut: renders the first 400 rows × 60 columns only; upgrade to virtual scrolling if larger previews are needed.
const MAX_ROWS = 400;
const MAX_COLS = 60;

interface Cell {
  r: number;
  c: number;
}

const MOVES: Record<string, [number, number]> = {
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
};

/** Excel-like grid: drag or Shift+arrows to select a range; detected/dataset ranges are tinted. */
@Component({
  selector: 'app-excel-grid',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:mouseup)': 'dragging = false' },
  template: `
    <div
      class="scroller"
      role="grid"
      tabindex="0"
      [attr.aria-label]="label() | translate"
      [attr.aria-rowcount]="view().cells.length + 1"
      [attr.aria-colcount]="view().cols.length + 1"
      (keydown)="onKey($event)"
    >
      <table (mousedown)="onDown($event)" (mouseover)="onOver($event)">
        <thead>
          <tr role="row">
            <th class="corner" scope="col"></th>
            @for (col of view().cols; track $index) {
              <th scope="col" class="mono" [class.on]="colOn($index)">{{ col }}</th>
            }
          </tr>
        </thead>
        <tbody>
          @for (row of view().cells; track r; let r = $index) {
            <tr role="row">
              <th scope="row" class="mono" [class.on]="rowOn(r)">{{ r + 1 }}</th>
              @for (cell of row; track c; let c = $index) {
                <td
                  role="gridcell"
                  [attr.data-cell]="r + '-' + c"
                  [attr.aria-selected]="inSelection(r, c)"
                  [class.sel]="inSelection(r, c)"
                  [class.cursor]="isCursor(r, c)"
                  [class.tinted]="tints().has(r + ':' + c)"
                  [style.--tint]="tints().get(r + ':' + c)"
                  [class.num]="isNumber(r, c)"
                >
                  {{ cell }}
                </td>
              }
            </tr>
          }
        </tbody>
      </table>
    </div>
    @if (view().truncated) {
      <p class="muted small note">{{ 'LOADER.GRID.TRUNCATED' | translate: { rows: maxRows } }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .scroller {
      overflow: auto;
      height: clamp(320px, 50vh, 920px);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: rgba(255, 255, 255, 0.9);
      user-select: none;
      &:focus-visible {
        outline: 2px solid var(--violet-600);
        outline-offset: 1px;
      }
    }
    table {
      border-collapse: separate;
      border-spacing: 0;
      font-size: var(--text-xs);
    }
    th {
      position: sticky;
      background: #f6f2fb;
      color: var(--muted);
      font-weight: 500;
      font-size: 11px;
      border-right: 1px solid var(--border);
      border-bottom: 1px solid var(--border);
      padding: 4px 8px;
      z-index: 1;
      &.on {
        background: var(--violet-100);
        color: var(--violet-800);
      }
    }
    thead th {
      top: 0;
      min-width: 72px;
      text-align: center;
    }
    tbody th {
      left: 0;
      min-width: 44px;
      text-align: right;
    }
    .corner {
      left: 0;
      z-index: 2;
      min-width: 44px;
    }
    td {
      height: 26px;
      max-width: 260px;
      padding: 0 8px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      color: var(--text);
      border-right: 1px solid #f0ebf7;
      border-bottom: 1px solid #f0ebf7;
      cursor: cell;
      &.num {
        text-align: right;
        font-variant-numeric: tabular-nums;
      }
      &.tinted {
        background: color-mix(in srgb, var(--tint) 16%, transparent);
      }
      &.sel {
        background: color-mix(in srgb, var(--violet-600) 18%, transparent);
      }
      &.cursor {
        box-shadow: inset 0 0 0 2px var(--violet-700);
      }
    }
    .note {
      margin: 6px 0 0;
    }
  `,
})
export class ExcelGridComponent {
  readonly rows = input.required<CellValue[][]>();
  readonly highlights = input<GridHighlight[]>([]);
  readonly label = input('LOADER.GRID.LABEL');
  readonly selection = model<CellRange | null>(null);

  private readonly ranges = inject(RangeService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly translate = inject(TranslateService);
  private readonly lang = toSignal(this.translate.onLangChange.pipe(map((e) => e.lang)), {
    initialValue: this.translate.getCurrentLang() ?? 'en',
  });

  protected readonly maxRows = MAX_ROWS;
  protected dragging = false;
  private anchor: Cell | null = null;
  private readonly cursor = signal<Cell | null>(null);

  protected readonly view = computed(() => {
    const rows = this.rows().slice(0, MAX_ROWS);
    const width = Math.min(MAX_COLS, rows.reduce((w, r) => Math.max(w, r.length), 0));
    const lang = this.lang();
    return {
      cols: Array.from({ length: width }, (_, i) => this.ranges.colLetter(i)),
      cells: rows.map((r) => Array.from({ length: width }, (_, c) => this.ranges.formatCell(r[c], lang))),
      truncated: this.rows().length > MAX_ROWS,
    };
  });

  /** "row:col" → colour; the first highlight wins (detected range under dataset ranges). */
  protected readonly tints = computed(() => {
    const out = new Map<string, string>();
    const height = this.view().cells.length;
    const width = this.view().cols.length;
    for (const h of [...this.highlights()].reverse()) {
      for (let r = h.range.r0; r <= Math.min(h.range.r1, height - 1); r++) {
        for (let c = h.range.c0; c <= Math.min(h.range.c1, width - 1); c++) out.set(`${r}:${c}`, h.color);
      }
    }
    return out;
  });

  protected inSelection(r: number, c: number): boolean {
    const s = this.selection();
    return !!s && this.ranges.contains(s, r, c);
  }
  protected isCursor(r: number, c: number): boolean {
    const k = this.cursor();
    return !!k && k.r === r && k.c === c;
  }
  protected rowOn(r: number): boolean {
    const s = this.selection();
    return !!s && r >= s.r0 && r <= s.r1;
  }
  protected colOn(c: number): boolean {
    const s = this.selection();
    return !!s && c >= s.c0 && c <= s.c1;
  }
  protected isNumber(r: number, c: number): boolean {
    return typeof this.rows()[r]?.[c] === 'number';
  }

  // One delegated listener per table instead of two per cell.
  protected onDown(e: MouseEvent): void {
    const cell = this.cellAt(e);
    if (e.button !== 0 || !cell) return;
    e.preventDefault();
    this.host.nativeElement.querySelector<HTMLElement>('.scroller')?.focus({ preventScroll: true });
    if (!(e.shiftKey && this.anchor)) this.anchor = cell;
    this.dragging = true;
    this.moveTo(cell);
  }

  protected onOver(e: MouseEvent): void {
    const cell = this.dragging ? this.cellAt(e) : null;
    if (cell) this.moveTo(cell);
  }

  private cellAt(e: Event): Cell | null {
    const key = (e.target as HTMLElement | null)?.closest('td')?.dataset['cell'];
    if (!key) return null;
    const [r, c] = key.split('-').map(Number);
    return { r, c };
  }

  protected onKey(e: KeyboardEvent): void {
    const move = MOVES[e.key];
    if (!move) return;
    e.preventDefault();
    const height = this.view().cells.length;
    const width = this.view().cols.length;
    if (!height || !width) return;
    const s = this.selection();
    const k = this.cursor();
    // The selection may have been set outside the grid (typed or detected range): restart from it.
    const from = k && s && this.ranges.contains(s, k.r, k.c) ? k : s ? { r: s.r0, c: s.c0 } : { r: 0, c: 0 };
    if (k !== from) this.anchor = from;
    const next = {
      r: Math.max(0, Math.min(height - 1, from.r + move[0])),
      c: Math.max(0, Math.min(width - 1, from.c + move[1])),
    };
    if (!(e.shiftKey && this.anchor)) this.anchor = next;
    this.moveTo(next);
    this.host.nativeElement
      .querySelector(`[data-cell="${next.r}-${next.c}"]`)
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  private moveTo(cell: Cell): void {
    const a = this.anchor ?? cell;
    this.cursor.set(cell);
    this.selection.set(this.ranges.normalize({ r0: a.r, c0: a.c, r1: cell.r, c1: cell.c }));
  }
}
