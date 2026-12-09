import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { DraftRegistry } from '../../services/draft-registry';
import {
  ACTION_DEFAULTS,
  ActionType,
  StepNaming,
  WIZARD_STEPS,
  WizardAction,
  WizardControlDefinition,
  WizardDraft,
  WizardLogic,
  WizardScheduling,
  WizardSource,
  emptyDefinition,
} from '../models/controle.model';
import { identityCandidates, isWizardDraft, stepValidity } from '../utils/wizard-rules';

let actionSeq = 0;

/** Wizard state (no HTTP). Root-scoped so an unfinished control survives navigation. */
@Injectable({ providedIn: 'root' })
export class ControleCreationService {
  private readonly state = signal<WizardDraft>({ currentStep: 0, definition: emptyDefinition() });

  readonly currentStep = computed(() => this.state().currentStep);
  readonly definition = computed(() => this.state().definition);
  readonly allColumns = computed(() => identityCandidates(this.definition().sources));
  /** The only place step validity is computed. */
  readonly stepValid = computed(() => stepValidity(this.definition()));
  readonly canAdvance = computed(() => this.stepValid()[this.currentStep()]);
  readonly canCreate = computed(() => this.stepValid().every(Boolean));
  readonly isDirty = computed(() => JSON.stringify(this.definition()) !== JSON.stringify(emptyDefinition()));

  constructor() {
    const unregister = inject(DraftRegistry).register<WizardDraft>({
      type: 'control-creation',
      schemaVersion: 1,
      serialize: () => structuredClone(this.state()),
      validate: isWizardDraft,
      restore: (draft) => this.restore(draft),
      clear: () => this.reset(),
      isDirty: () => this.isDirty(),
    });
    inject(DestroyRef).onDestroy(unregister);
  }

  isStepValid(step: number): boolean {
    return this.stepValid()[step] ?? false;
  }

  goTo(step: number): void {
    const currentStep = Math.max(0, Math.min(WIZARD_STEPS - 1, step));
    this.state.update((s) => ({ ...s, currentStep }));
  }

  updateNaming(patch: Partial<StepNaming>): void {
    this.patch((d) => ({ naming: { ...d.naming, ...patch } }));
  }

  /** Replaces the sources; identity columns that no longer exist are dropped. */
  setSources(sources: WizardSource[]): void {
    const columns = identityCandidates(sources);
    this.patch((d) => ({
      sources,
      logic: { ...d.logic, identityColumns: d.logic.identityColumns.filter((c) => columns.includes(c)) },
    }));
  }

  patchLogic(patch: Partial<WizardLogic>): void {
    this.patch((d) => ({ logic: { ...d.logic, ...patch } }));
  }

  toggleIdentityColumn(name: string): void {
    this.patch((d) => {
      const cols = d.logic.identityColumns;
      return { logic: { ...d.logic, identityColumns: cols.includes(name) ? cols.filter((c) => c !== name) : [...cols, name] } };
    });
  }

  addAction(type: ActionType): void {
    const action: WizardAction = { id: `act-${++actionSeq}-${Date.now()}`, type, trigger: 'on_ko', config: { ...ACTION_DEFAULTS[type] } };
    this.patch((d) => ({ actions: [...d.actions, action] }));
  }

  removeAction(id: string): void {
    this.patch((d) => ({ actions: d.actions.filter((a) => a.id !== id) }));
  }

  patchAction(id: string, patch: Partial<Pick<WizardAction, 'trigger' | 'config'>>): void {
    this.patch((d) => ({ actions: d.actions.map((a) => (a.id === id ? { ...a, ...patch } : a)) }));
  }

  setActionConfig(id: string, key: string, value: string): void {
    this.patch((d) => ({ actions: d.actions.map((a) => (a.id === id ? { ...a, config: { ...a.config, [key]: value } } : a)) }));
  }

  setScheduling(patch: Partial<WizardScheduling>): void {
    this.patch((d) => ({ scheduling: { ...d.scheduling, ...patch } }));
  }

  reset(): void {
    this.state.set({ currentStep: 0, definition: emptyDefinition() });
  }

  restore(snapshot: WizardDraft): void {
    this.state.set(structuredClone(snapshot));
  }

  private patch(fn: (d: WizardControlDefinition) => Partial<WizardControlDefinition>): void {
    this.state.update((s) => ({ ...s, definition: { ...s.definition, ...fn(s.definition) } }));
  }
}
