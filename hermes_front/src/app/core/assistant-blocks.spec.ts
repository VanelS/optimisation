import { parseAssistantMessage } from './assistant-blocks';

const block = (json: string) => `<<<HERMES_ACTION>>>\n${json}\n<<<END_HERMES_ACTION>>>`;

describe('parseAssistantMessage', () => {
  it('leaves an answer without blocks untouched', () => {
    expect(parseAssistantMessage('Two sections are KO.')).toEqual({ text: 'Two sections are KO.', actions: [] });
  });

  it('extracts a filter and removes the block from the text', () => {
    const answer = `Here they are.\n${block('{"type":"filter","control":"manager","status":"KO","ko_rules":["unit_mgr"],"search":" Paris "}')}`;
    expect(parseAssistantMessage(answer)).toEqual({
      text: 'Here they are.',
      actions: [{ type: 'filter', control: 'manager', status: 'KO', ko_rules: ['unit_mgr'], search: 'Paris' }],
    });
  });

  it('keeps only the known fields of a filter and drops an empty one', () => {
    const odd = block('{"type":"filter","control":"hr","status":"DONE","ko_rules":["service","drop table","service"]}');
    expect(parseAssistantMessage(odd).actions).toEqual([{ type: 'filter', ko_rules: ['service'] }]);
    expect(parseAssistantMessage(block('{"type":"filter","status":"maybe"}')).actions).toEqual([]);
  });

  it('extracts settings operations as they are, for the back end to validate', () => {
    const operation = { op: 'update', sheet: 'DefaultService_BU_Section', match: { Section: '2F1' }, row: { Service: 'HP' } };
    const parsed = parseAssistantMessage(`I suggest this.${block(JSON.stringify({ type: 'settings', operations: [operation] }))}`);
    expect(parsed).toEqual({ text: 'I suggest this.', actions: [{ type: 'settings', operations: [operation] }] });
  });

  it('refuses a settings proposal with an unknown operation, no sheet, or too many rows', () => {
    const proposals = [
      { type: 'settings', operations: [{ op: 'delete', sheet: 'Default_EntityService' }] },
      { type: 'settings', operations: [{ op: 'add' }] },
      { type: 'settings', operations: [{ op: 'add', sheet: 's' }, 'nope'] },
      { type: 'settings', operations: Array.from({ length: 51 }, () => ({ op: 'add', sheet: 's' })) },
      { type: 'settings', operations: [] },
    ];
    for (const p of proposals) expect(parseAssistantMessage(block(JSON.stringify(p))).actions).toEqual([]);
  });

  it('drops malformed, unknown and unterminated blocks without showing them', () => {
    expect(parseAssistantMessage(`A ${block('{not json')} B`)).toEqual({ text: 'A  B', actions: [] });
    expect(parseAssistantMessage(block('{"type":"run_sql","query":"x"}')).actions).toEqual([]);
    expect(parseAssistantMessage('Cut answer <<<HERMES_ACTION>>>{"type":"filter","sta')).toEqual({ text: 'Cut answer', actions: [] });
  });

  it('keeps at most one action of each type', () => {
    const two = block('{"type":"filter","status":"KO"}') + block('{"type":"filter","status":"OK"}');
    expect(parseAssistantMessage(two).actions).toEqual([{ type: 'filter', status: 'KO' }]);
  });
});
