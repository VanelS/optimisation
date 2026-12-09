import { TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';
import { ToastService } from '../core/toast.service';
import { DraftHandler, DraftRegistry } from './draft-registry';
import { getDraftRoute, isResumableType } from './draft-routes';

interface Form {
  name: string;
}

function handler(overrides: Partial<DraftHandler<Form>> = {}): DraftHandler<Form> {
  return {
    type: 'control-creation',
    schemaVersion: 2,
    serialize: () => ({ name: 'x' }),
    validate: (p): p is Form => typeof (p as Form)?.name === 'string',
    restore: vi.fn(),
    clear: vi.fn(),
    isDirty: () => true,
    ...overrides,
  };
}

describe('DraftRegistry', () => {
  let registry: DraftRegistry;
  let toast: ToastService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    registry = TestBed.inject(DraftRegistry);
    toast = TestBed.inject(ToastService);
    vi.spyOn(toast, 'show').mockImplementation(() => undefined);
  });

  it('restores immediately when the handler is registered', () => {
    const h = handler();
    registry.register(h);
    registry.queueRestore('control-creation', 2, { name: 'saved' });
    expect(h.restore).toHaveBeenCalledWith({ name: 'saved' });
  });

  it('holds a restore until the handler registers (after navigation)', () => {
    registry.queueRestore('control-creation', 2, { name: 'saved' });
    const h = handler();
    registry.register(h);
    expect(h.restore).toHaveBeenCalledWith({ name: 'saved' });
  });

  it('discards incompatible or invalid drafts with a toast', () => {
    const h = handler();
    registry.register(h);
    registry.queueRestore('control-creation', 1, { name: 'old schema' });
    registry.queueRestore('control-creation', 2, { wrong: true });
    expect(h.restore).not.toHaveBeenCalled();
    expect(toast.show).toHaveBeenCalledTimes(2);
  });

  it('unregisters only its own handler and lists dirty ones', () => {
    const unregister = registry.register(handler());
    const clean = handler({ type: 'dataset-store', isDirty: () => false });
    registry.register(clean);
    expect(registry.dirty().map((h) => h.type)).toEqual(['control-creation']);
    unregister();
    expect(registry.all()).toEqual([clean]);
  });

  it('clearAll clears handlers and drops pending restores', () => {
    const h = handler();
    registry.register(h);
    registry.queueRestore('dataset-store', 1, {});
    registry.clearAll();
    expect(h.clear).toHaveBeenCalled();
    const later = handler({ type: 'dataset-store', schemaVersion: 1 });
    registry.register(later);
    expect(later.restore).not.toHaveBeenCalled();
  });
});

describe('getDraftRoute', () => {
  it('maps each draft type to the page that reopens it', () => {
    expect(getDraftRoute('control-creation', {})).toBe('/parametres');
    expect(getDraftRoute('dataset-store', null)).toBe('/charger-donnees');
    expect(getDraftRoute('control-detail', { controlId: 'ME-001', tab: 'rules' })).toBe(
      '/controls/ME-001/rules',
    );
    expect(getDraftRoute('control-detail', { controlId: 'a/b' })).toBe('/controls/a%2Fb/results');
    expect(getDraftRoute('control-detail', { controlId: 'X', tab: '../evil' })).toBe(
      '/controls/X/results',
    );
  });

  it('returns null for unresumable or unknown drafts', () => {
    expect(getDraftRoute('disposition', {})).toBeNull();
    expect(getDraftRoute('control-detail', {})).toBeNull();
    expect(getDraftRoute('unknown', {})).toBeNull();
    expect(getDraftRoute('toString', {})).toBeNull();
    expect(isResumableType('disposition')).toBe(false);
    expect(isResumableType('control-detail')).toBe(true);
  });
});
