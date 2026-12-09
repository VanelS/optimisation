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
