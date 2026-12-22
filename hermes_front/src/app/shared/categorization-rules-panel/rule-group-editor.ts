import { ChangeDetectionStrategy, Component, input, output, signal } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { formatCondition } from '../../core/categorization-expression';
import {
  BuilderCondition,
  BuilderGroup,
  BuilderNode,
  GroupMode,
  MAX_GROUP_DEPTH,
  Operator,
  TRANSFORMS,
  Transform,
  conditionProblem,
  isListOperator,
  isNumberOperand,
  needsValue,
  newCondition,
  newGroup,
  operatorsFor,
} from '../../core/rule-builder';
import { IconComponent } from '../icon.component';

const MAX_SUGGESTIONS = 50;

/**
 * One group of the rule builder: its conditions (column, operator, value) and its nested groups.
 * Immutable: every change emits the new group, the dialog keeps the tree.
 */
@Component({
  selector: 'hermes-rule-group-editor',
  imports: [TranslatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './rule-group-editor.html',
  styleUrl: './rule-group-editor.scss',
})
export class RuleGroupEditor {
  readonly group = input.required<BuilderGroup>();
  readonly depth = input(0);
  /** Unique within the page; also prefixes the ids of the value lists. */
  readonly idPrefix = input.required<string>();
  /** id of the `<datalist>` of column names, rendered once by the dialog. */
  readonly columnsListId = input<string | null>(null);
  /** Values seen in the data, by column name. */
  readonly samples = input<Record<string, string[]>>({});
  /** Say what is missing on each line (after a first attempt to validate). */
  readonly showProblems = input(false);
  readonly disabled = input(false);

  readonly changed = output<BuilderGroup>();
  readonly removed = output<void>();

  protected readonly modes: readonly GroupMode[] = ['all', 'any', 'none'];
  protected readonly transforms = TRANSFORMS;
  protected readonly maxDepth = MAX_GROUP_DEPTH;
  protected readonly format = formatCondition;
  protected readonly operators = (c: BuilderCondition) => operatorsFor(c.transform);
  protected readonly needsValue = needsValue;
  protected readonly isList = isListOperator;
  protected readonly isNumber = isNumberOperand;
  /** Lines whose transformation select is shown although none is chosen yet. */
  protected readonly opened = signal<ReadonlySet<number>>(new Set());

  protected problem(c: BuilderCondition): string | null {
    return this.showProblems() ? conditionProblem(c) : null;
  }

  protected suggestions(c: BuilderCondition): string[] {
    return c.transform === 'none' ? (this.samples()[c.column.trim()] ?? []).slice(0, MAX_SUGGESTIONS) : [];
  }

  protected setMode(mode: string): void {
    this.changed.emit({ ...this.group(), mode: mode as GroupMode });
  }

  protected patch(index: number, patch: Partial<BuilderCondition>): void {
    const child = this.group().children[index];
    if (child?.kind === 'condition') this.replace(index, { ...child, ...patch });
  }

  protected setOperator(index: number, operator: string): void {
    this.patch(index, { operator: operator as Operator });
  }

  protected setTransform(index: number, value: string): void {
    const child = this.group().children[index];
    if (child?.kind !== 'condition') return;
    const transform = value as Transform;
    // A text and a number do not share their operators: an operator the new operand does not have falls back to "equals".
    const operator = operatorsFor(transform).includes(child.operator) ? child.operator : 'eq';
    const sameKind = isNumberOperand(transform) === isNumberOperand(child.transform);
    this.replace(index, { ...child, transform, transformArg: '', operator, value: sameKind ? child.value : '', values: sameKind ? child.values : [] });
    if (transform === 'none') this.setOpened(index, false);
  }

  protected toggleTransform(index: number): void {
    const child = this.group().children[index];
    if (child?.kind !== 'condition') return;
    if (child.transform !== 'none') this.setTransform(index, 'none');
    else this.setOpened(index, !this.opened().has(index));
  }

  /** Values of a list, separated by semicolons. */
  protected setValues(index: number, text: string): void {
    this.patch(index, { values: text.split(';').map((v) => v.trim()).filter((v) => v !== '') });
  }

  protected replace(index: number, node: BuilderNode): void {
    const children = this.group().children.map((child, i) => (i === index ? node : child));
    this.changed.emit({ ...this.group(), children });
  }

  protected remove(index: number): void {
    this.opened.set(new Set());
    this.changed.emit({ ...this.group(), children: this.group().children.filter((_, i) => i !== index) });
  }

  protected addCondition(): void {
    this.changed.emit({ ...this.group(), children: [...this.group().children, newCondition()] });
  }

  protected addGroup(): void {
    this.changed.emit({ ...this.group(), children: [...this.group().children, newGroup()] });
  }

  private setOpened(index: number, open: boolean): void {
    const next = new Set(this.opened());
    if (open) next.add(index);
    else next.delete(index);
    this.opened.set(next);
  }
}
