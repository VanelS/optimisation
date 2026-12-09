import { assistantErrorCode, confirmKey, confirmationKey, readSession, turnKey, writeSession } from './assistant.models';

describe('assistant session helpers', () => {
  beforeEach(() => sessionStorage.clear());

  it('uses the documented sessionStorage keys', () => {
    expect(turnKey('c1')).toBe('hermes-assistant-turn:c1');
    expect(confirmKey('op', 3, 'ab')).toBe('hermes-assistant-confirm:op:3:ab');
  });

  it('keeps one idempotency key per operation revision and preparation', () => {
    const first = confirmationKey('op', 3, 'ab');
    expect(confirmationKey('op', 3, 'ab')).toBe(first);
    expect(sessionStorage.getItem('hermes-assistant-confirm:op:3:ab')).toBe(first);
    expect(confirmationKey('op', 4, 'ab')).not.toBe(first);
    expect(confirmationKey('op', 3, 'cd')).not.toBe(first);
  });

  it('round-trips and clears values', () => {
    writeSession('k', 'v');
    expect(readSession('k')).toBe('v');
    writeSession('k', null);
    expect(readSession('k')).toBeNull();
  });

  it('reads the error code of an assistant ErrorDetail only', () => {
    expect(assistantErrorCode({ error: { detail: { code: 'conversation_busy', message: 'x' } } })).toBe('conversation_busy');
    expect(assistantErrorCode({ error: { detail: 'plain text' } })).toBeNull();
    expect(assistantErrorCode(null)).toBeNull();
  });
});
