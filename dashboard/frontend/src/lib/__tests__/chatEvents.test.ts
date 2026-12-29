import { describe, it, expect } from 'vitest'
import { iterSSEFrames, parseChatEvent } from '../chatEvents'

describe('parseChatEvent', () => {
  it('maps backend class names to normalized events', () => {
    expect(parseChatEvent({ event: 'TextDelta', data: '{"content":"AGENT"}' })).toEqual({
      type: 'text_delta',
      content: 'AGENT',
    })
    expect(parseChatEvent({ event: 'ToolUse', data: '{"id":"t1","name":"read","input":{"path":"a.py"}}' })).toEqual({
      type: 'tool_use',
      id: 't1',
      name: 'read',
      input: { path: 'a.py' },
    })
    expect(parseChatEvent({ event: 'ToolResult', data: '{"id":"t1","content":"ok"}' })).toEqual({
      type: 'tool_result',
      id: 't1',
      content: 'ok',
    })
    expect(parseChatEvent({ event: 'AssistantMessage', data: '{"content":"hi","tool_calls":[]}' })).toEqual({
      type: 'assistant_message',
      content: 'hi',
      tool_calls: [],
    })
    expect(parseChatEvent({ event: 'done', data: '{}' })).toEqual({ type: 'done' })
  })

  it('accepts legacy payload type and ignores unknown events', () => {
    expect(parseChatEvent({ data: '{"type":"text_delta","content":"legacy"}' })).toEqual({
      type: 'text_delta',
      content: 'legacy',
    })
    expect(parseChatEvent({ event: 'ping', data: '{}' })).toBeNull()
    expect(parseChatEvent({ event: 'TextDelta', data: 'not json' })).toBeNull()
  })
})

describe('iterSSEFrames', () => {
  it('parses frames split across chunk boundaries and skips comments', async () => {
    const raw = ': heartbeat\r\nevent: TextDelta\r\ndata: {"content":"AG"}\r\n\r\nevent: TextDelta\ndata: {"content":"ENT-OS-OK"}\n\nevent: done\ndata: {}\n\n'
    const bytes = new TextEncoder().encode(raw)
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 7) {
          controller.enqueue(bytes.slice(i, i + 7))
        }
        controller.close()
      },
    })

    const frames = []
    for await (const frame of iterSSEFrames(body)) frames.push(frame)
    expect(frames).toEqual([
      { event: 'TextDelta', data: '{"content":"AG"}' },
      { event: 'TextDelta', data: '{"content":"ENT-OS-OK"}' },
      { event: 'done', data: '{}' },
    ])
    expect(frames.map(parseChatEvent).map(e => (e?.type === 'text_delta' ? e.content : ''))).toEqual([
      'AG',
      'ENT-OS-OK',
      '',
    ])
  })
})
