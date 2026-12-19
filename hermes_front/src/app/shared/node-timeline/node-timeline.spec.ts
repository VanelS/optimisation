import { nodeStates } from './node-timeline';

describe('nodeStates', () => {
  it('marks every node done for a succeeded run', () => {
    expect(nodeStates('succeeded', 'action')).toEqual(['done', 'done', 'done', 'done']);
  });

  it('marks earlier nodes done and the current one running', () => {
    expect(nodeStates('running', 'process_control')).toEqual(['done', 'done', 'current', 'pending']);
  });

  it('marks the failing node failed', () => {
    expect(nodeStates('failed', 'data_transformation')).toEqual(['done', 'failed', 'pending', 'pending']);
    expect(nodeStates('failed', null)).toEqual(['failed', 'pending', 'pending', 'pending']);
  });

  it('keeps a queued run fully pending', () => {
    expect(nodeStates('queued', null)).toEqual(['pending', 'pending', 'pending', 'pending']);
  });
});

describe('NodeTimeline with its own items', () => {
  it('draws the items it is given instead of the four pipeline nodes', async () => {
    const { TestBed } = await import('@angular/core/testing');
    const { provideTranslateService } = await import('@ngx-translate/core');
    const { NodeTimeline } = await import('./node-timeline');
    TestBed.configureTestingModule({ providers: [provideTranslateService()] });
    const fixture = TestBed.createComponent(NodeTimeline);
    fixture.componentRef.setInput('status', 'running');
    fixture.componentRef.setInput('items', [
      { key: 'enrichment/data_ingestion', state: 'done', label: 'Lecture des sources' },
      { key: 'enrichment/process_control', state: 'current', label: 'Contrôles de cohérence' },
      { key: 'enrichment/action', state: 'pending', label: 'Fichiers' },
    ]);
    await fixture.whenStable();

    const nodes = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.node')];
    expect(nodes.map((node) => node.querySelector('.label')?.textContent?.trim())).toEqual([
      'Lecture des sources',
      'Contrôles de cohérence',
      'Fichiers',
    ]);
    expect(nodes.map((node) => node.className.replace('node', '').trim())).toEqual(['done', 'current', 'pending']);
    expect(nodes[1].getAttribute('aria-current')).toBe('step');
  });
});
