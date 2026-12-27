import { ApiClientError, getApiBaseUrl } from './client';
import type { CartView, OrderSseSnapshot, OrderSseUpdate } from '../types/api';
import { redactStreamingChunk, redactUiObject } from '../utils/redaction';

export interface ParsedSseEvent {
  event: string;
  data: Record<string, unknown>;
}

export async function consumeAuthenticatedSse(
  path: string,
  options: {
    method: 'GET' | 'POST';
    token: string;
    body?: unknown;
    signal?: AbortSignal;
    onEvent: (ev: ParsedSseEvent) => void;
  },
): Promise<void> {
  const headers = new Headers();
  headers.set('Authorization', `Bearer ${options.token}`);
  headers.set('Accept', 'text/event-stream');
  if (options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    method: options.method,
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  });

  if (!response.ok) {
    let errCode = 'SSE_ERROR';
    let errMsg = `SSE request failed (${response.status})`;
    try {
      const parsed = (await response.json()) as { error?: { code?: string; message?: string } };
      if (parsed.error?.code) {
        errCode = parsed.error.code;
      }
      if (parsed.error?.message) {
        errMsg = parsed.error.message;
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new ApiClientError(response.status, errCode, errMsg);
  }

  if (!response.body) {
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const processBlock = (block: string): void => {
    const trimmed = block.trim();
    if (!trimmed) {
      return;
    }
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const rawLine of trimmed.split(/\r?\n/)) {
      if (rawLine.startsWith(':')) {
        continue;
      }
      if (rawLine.startsWith('event:')) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith('data:')) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }
    if (dataLines.length === 0) {
      return;
    }
    try {
      const parsed = JSON.parse(dataLines.join('\n')) as Record<string, unknown>;
      const safeData =
        eventName === 'delta' && typeof parsed.content === 'string'
          ? { ...parsed, content: redactStreamingChunk(parsed.content) }
          : redactUiObject(parsed);
      options.onEvent({ event: eventName, data: safeData });
    } catch {
      // skip malformed SSE payload
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      if (buffer.trim()) {
        processBlock(buffer);
      }
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() ?? '';
    for (const part of parts) {
      processBlock(part);
    }
  }
}

export interface GenieStreamCallbacks {
  onSession?: (sessionId: string) => void;
  onDelta?: (chunk: string) => void;
  onToolStart?: (toolName: string) => void;
  onToolResult?: (toolName: string, summary: string) => void;
  onToolError?: (toolName: string, code: string, summary: string) => void;
  onCartSync?: (cart: CartView) => void;
  onConfirmationRequired?: (payload: Record<string, unknown>) => void;
  onDone?: (sessionId: string) => void;
}

export async function streamGenieChat(
  token: string,
  payload: { message: string; session_id?: string | null },
  callbacks: GenieStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  await consumeAuthenticatedSse('/api/genie/chat/stream', {
    method: 'POST',
    token,
    body: payload.session_id ? { message: payload.message, session_id: payload.session_id } : { message: payload.message },
    signal,
    onEvent: ({ event, data }) => {
      if (event === 'session' && typeof data.session_id === 'string') {
        callbacks.onSession?.(data.session_id);
      } else if (event === 'delta' && typeof data.content === 'string') {
        callbacks.onDelta?.(data.content);
      } else if (event === 'tool_start' && typeof data.tool_name === 'string') {
        callbacks.onToolStart?.(data.tool_name);
      } else if (event === 'tool_result' && typeof data.tool_name === 'string') {
        callbacks.onToolResult?.(data.tool_name, String(data.summary ?? 'Completed'));
      } else if (event === 'tool_error' && typeof data.tool_name === 'string') {
        callbacks.onToolError?.(
          data.tool_name,
          String(data.code ?? 'TOOL_ERROR'),
          String(data.summary ?? 'Tool failed'),
        );
      } else if (event === 'cart_sync') {
        callbacks.onCartSync?.(data as unknown as CartView);
      } else if (event === 'confirmation_required') {
        callbacks.onConfirmationRequired?.(data);
      } else if (event === 'done' && typeof data.session_id === 'string') {
        callbacks.onDone?.(data.session_id);
      }
    },
  });
}

export function subscribeOrderEvents(
  token: string,
  handlers: {
    onSnapshot: (snapshot: OrderSseSnapshot) => void;
    onOrderStatus: (update: OrderSseUpdate) => void;
    onError?: (err: unknown) => void;
  },
  signal: AbortSignal,
): void {
  void consumeAuthenticatedSse('/api/orders/events', {
    method: 'GET',
    token,
    signal,
    onEvent: ({ event, data }) => {
      if (event === 'snapshot') {
        handlers.onSnapshot(data as unknown as OrderSseSnapshot);
      } else if (event === 'order_status') {
        handlers.onOrderStatus(data as unknown as OrderSseUpdate);
      }
    },
  }).catch((err: unknown) => {
    if (signal.aborted) {
      return;
    }
    handlers.onError?.(err);
  });
}
