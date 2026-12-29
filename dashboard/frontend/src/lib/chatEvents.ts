export type NormalizedEvent =
  | { type: "text_delta"; content: string }
  | { type: "tool_use"; id: string; name: string; input: unknown }
  | { type: "tool_result"; id: string; content: string }
  | {
      type: "assistant_message";
      content: string;
      tool_calls: { id: string; name: string; input: unknown; result?: string }[];
    }
  | { type: "done" };

export interface SSEFrame {
  event?: string;
  data: string;
}

/** Parse one SSE frame from /api/chat/send into a NormalizedEvent. */
export function parseChatEvent(frame: SSEFrame): NormalizedEvent | null {
  let payload: unknown;
  try {
    payload = JSON.parse(frame.data);
  } catch {
    return null;
  }
  if (!payload || typeof payload !== "object") return null;
  const data = payload as Record<string, unknown>;

  const rawType = frame.event ?? (typeof data.type === "string" ? data.type : "");
  const type = String(rawType).toLowerCase();
  switch (type) {
    case "textdelta":
    case "text_delta":
      return { type: "text_delta", content: String(data.content ?? "") };
    case "tooluse":
    case "tool_use":
      return { type: "tool_use", id: String(data.id ?? ""), name: String(data.name ?? ""), input: data.input };
    case "toolresult":
    case "tool_result":
      return { type: "tool_result", id: String(data.id ?? ""), content: String(data.content ?? "") };
    case "assistantmessage":
    case "assistant_message":
      return {
        type: "assistant_message",
        content: String(data.content ?? ""),
        tool_calls: Array.isArray(data.tool_calls)
          ? (data.tool_calls as { id: string; name: string; input: unknown; result?: string }[])
          : [],
      };
    case "done":
      return { type: "done" };
    default:
      return null;
  }
}

/** Yield SSE frames from a streaming fetch response body (handles chunk boundaries and CRLF). */
export async function* iterSSEFrames(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<SSEFrame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const parseBlock = (block: string): SSEFrame | null => {
    let event: string | undefined;
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(":")) continue;
      const colon = rawLine.indexOf(":");
      const field = colon === -1 ? rawLine : rawLine.slice(0, colon);
      const value = colon === -1 ? "" : rawLine.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") dataLines.push(value);
    }
    if (!dataLines.length) return null;
    return { event, data: dataLines.join("\n") };
  };

  try {
    while (true) {
      if (signal?.aborted) return;
      const { done, value } = await reader.read();
      if (done) break;
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = parseBlock(buffer.slice(0, boundary));
        if (frame) yield frame;
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    const frame = parseBlock(buffer);
    if (frame) yield frame;
  } finally {
    reader.releaseLock();
  }
}
