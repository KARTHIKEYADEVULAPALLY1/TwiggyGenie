import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiClientError, fetchGenieHistoryApi } from '../api/client';
import { streamGenieChat } from '../api/sse';
import { ToolTraceList } from '../components/ToolTraceList';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import { useCart } from '../context/CartContext';
import type { ToolTraceItem } from '../types/api';
import {
  redactStreamingChunk,
  redactUiObject,
  redactUiText,
  stripCatalogTags,
} from '../utils/redaction';

interface UiChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  traces: ToolTraceItem[];
  confirmationPrompt?: Record<string, unknown> | null;
}

const STARTER_PROMPTS = [
  'Open biryani places in Hyderabad',
  'Best mutton biryani',
  'Show my saved preferences',
  'Order 1 D0001',
] as const;

function formatChatError(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.status === 409) {
      return err.message && !/^SSE request failed/i.test(err.message)
        ? err.message
        : 'Another request is already running for this chat session (409 Conflict). Please retry.';
    }
    return err.message || `Request failed (${err.status}). Please try again.`;
  }
  if (err instanceof TypeError || (err instanceof Error && /network|fetch/i.test(err.message))) {
    return 'Network error while connecting to Genie. Check your connection and retry.';
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return 'Genie stream failed. Please try again.';
}

export function GeniePage() {
  const { token, user, refreshProfile } = useAuth();
  const { applyCartSync, refreshCart } = useCart();

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [inputText, setInputText] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [failedPrompt, setFailedPrompt] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const messagesListRef = useRef<HTMLDivElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!token) {
      return;
    }
    let active = true;
    void fetchGenieHistoryApi(token)
      .then((res) => {
        if (!active || res.sessions.length === 0) {
          return;
        }
        const latest = res.sessions[0];
        setSessionId(latest.session_id);
        setMessages(
          latest.messages.map((m) => ({
            id: m.id,
            role: m.role,
            content: redactUiText(stripCatalogTags(m.content)),
            traces: redactUiObject(m.tool_traces),
          })),
        );
      })
      .catch(() => {
        // Ignore initial empty history error
      });
    return () => {
      active = false;
      abortRef.current?.abort();
    };
  }, [token]);

  useEffect(() => {
    const container = messagesListRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
    const endNode = messagesEndRef.current;
    if (endNode && typeof endNode.scrollIntoView === 'function') {
      endNode.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [messages, streaming, error]);

  const handleNewChat = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
    setStreamingMessageId(null);
    setSessionId(null);
    setMessages([]);
    setInputText('');
    setError(null);
    setFailedPrompt(null);
  };

  const sendMessage = async (text: string, options?: { isRetry?: boolean }) => {
    const trimmed = text.trim();
    if (!token || !trimmed || streaming) {
      return;
    }
    setError(null);
    setFailedPrompt(null);
    if (!options?.isRetry) {
      setInputText('');
    }

    const now = Date.now();
    const userMsgId = `u-${now}`;
    const assistantMsgId = `a-${now}`;

    setMessages((prev) => {
      const cleaned = options?.isRetry
        ? prev.filter((m, idx) => {
            const isTrailingEmptyAssistant =
              idx === prev.length - 1 &&
              m.role === 'assistant' &&
              !m.content.trim() &&
              m.traces.length === 0;
            return !isTrailingEmptyAssistant;
          })
        : prev;

      if (
        options?.isRetry &&
        cleaned.length > 0 &&
        cleaned[cleaned.length - 1].role === 'user' &&
        cleaned[cleaned.length - 1].content === redactUiText(trimmed)
      ) {
        return [
          ...cleaned,
          { id: assistantMsgId, role: 'assistant', content: '', traces: [], confirmationPrompt: null },
        ];
      }

      return [
        ...cleaned,
        { id: userMsgId, role: 'user', content: redactUiText(trimmed), traces: [] },
        { id: assistantMsgId, role: 'assistant', content: '', traces: [], confirmationPrompt: null },
      ];
    });

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);
    setStreamingMessageId(assistantMsgId);

    try {
      await streamGenieChat(
        token,
        { message: trimmed, session_id: sessionId },
        {
          onSession: (sid) => setSessionId(sid),
          onDelta: (chunk) => {
            const safeChunk = redactStreamingChunk(chunk);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: `${m.content}${safeChunk}` } : m,
              ),
            );
          },
          onToolStart: (toolName) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      traces: [
                        ...m.traces,
                        { tool_name: toolName, status: 'running', summary: `Running ${toolName}...` },
                      ],
                    }
                  : m,
              ),
            );
          },
          onToolResult: (toolName, summary) => {
            const safeSummary = redactUiText(summary);
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantMsgId) {
                  return m;
                }
                const nextTraces = [...m.traces];
                const idx = nextTraces.findIndex(
                  (t) => t.tool_name === toolName && t.status === 'running',
                );
                const updated: ToolTraceItem = {
                  tool_name: toolName,
                  status: 'succeeded',
                  summary: safeSummary,
                };
                if (idx >= 0) {
                  nextTraces[idx] = updated;
                } else {
                  nextTraces.push(updated);
                }
                return { ...m, traces: nextTraces };
              }),
            );
            if (toolName === 'update_profile') {
              void refreshProfile();
            }
            if (toolName === 'place_order') {
              void refreshCart();
            }
          },
          onToolError: (toolName, code, summary) => {
            const safeSummary = redactUiText(summary);
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantMsgId) {
                  return m;
                }
                const nextTraces = [...m.traces];
                const idx = nextTraces.findIndex(
                  (t) => t.tool_name === toolName && t.status === 'running',
                );
                const updated: ToolTraceItem = {
                  tool_name: toolName,
                  status: 'failed',
                  code,
                  summary: safeSummary,
                };
                if (idx >= 0) {
                  nextTraces[idx] = updated;
                } else {
                  nextTraces.push(updated);
                }
                return { ...m, traces: nextTraces };
              }),
            );
          },
          onCartSync: (syncedCart) => {
            applyCartSync(syncedCart);
          },
          onConfirmationRequired: (payload) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, confirmationPrompt: redactUiObject(payload) }
                  : m,
              ),
            );
          },
          onDone: (sid) => setSessionId(sid),
        },
        controller.signal,
      );
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(formatChatError(err));
        setFailedPrompt(trimmed);
        setMessages((prev) =>
          prev.filter(
            (m) => !(m.id === assistantMsgId && !m.content.trim() && m.traces.length === 0),
          ),
        );
      }
    } finally {
      setStreaming(false);
      setStreamingMessageId(null);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendMessage(inputText);
  };

  const handleRetry = () => {
    if (!failedPrompt || streaming) {
      return;
    }
    void sendMessage(failedPrompt, { isRetry: true });
  };

  return (
    <WorkspaceShell>
      <div className="flex flex-col rounded-lg border border-slate-200 bg-white shadow-sm">
        <header className="border-b border-slate-100 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h1 className="text-lg font-bold text-slate-900">Twiggy Genie Assistant</h1>
              <p className="text-xs text-slate-600">
                Uses authenticated remote MCP tools with live trace &amp; backend confirmation gates.
              </p>
            </div>
            <div className="flex items-center gap-2">
              {sessionId && (
                <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                  Session {sessionId.slice(0, 8)}
                </span>
              )}
              <button
                type="button"
                onClick={handleNewChat}
                className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:border-orange-300 hover:bg-orange-50 hover:text-orange-700"
              >
                New Chat
              </button>
            </div>
          </div>

          {user && (
            <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                Diet: {user.diet}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                City: {user.city}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                Budget: {user.budget !== null ? `₹${user.budget}` : 'None (null)'}
              </span>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                Allergens: {user.allergens.length > 0 ? user.allergens.join(', ') : 'none'}
              </span>
            </div>
          )}
        </header>

        <div
          ref={messagesListRef}
          aria-live="polite"
          className="min-h-[360px] max-h-[540px] space-y-4 overflow-y-auto p-4"
        >
          {messages.length === 0 && (
            <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center">
              <p className="text-xs text-slate-500">
                Ask Genie to find safe restaurants, inspect menus, add dishes, preview your order,
                or track deliveries.
              </p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={streaming}
                    onClick={() => void sendMessage(prompt)}
                    className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-orange-300 hover:bg-orange-50 hover:text-orange-700 disabled:opacity-50"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg) => {
            const promptKind = msg.confirmationPrompt?.kind;
            const cleanedContent = stripCatalogTags(redactUiText(msg.content));
            const isActiveStreamingBubble = streaming && msg.id === streamingMessageId;
            return (
              <div
                key={msg.id}
                className={`flex flex-col ${msg.role === 'user' ? 'items-end' : 'items-start'}`}
              >
                <div
                  className={`max-w-[90%] rounded-lg px-3.5 py-2.5 text-sm ${
                    msg.role === 'user'
                      ? 'bg-orange-600 text-white'
                      : 'border border-slate-200 bg-slate-50 text-slate-900'
                  }`}
                >
                  {cleanedContent ? (
                    <p className="whitespace-pre-wrap">{cleanedContent}</p>
                  ) : isActiveStreamingBubble ? (
                    <span
                      aria-label="Genie is typing"
                      className="inline-flex items-center gap-1.5 text-xs text-slate-500"
                    >
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-orange-500" />
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-orange-500 [animation-delay:150ms]" />
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-orange-500 [animation-delay:300ms]" />
                      <span>Thinking...</span>
                    </span>
                  ) : null}
                </div>

                {msg.role === 'assistant' && <ToolTraceList traces={msg.traces} />}

                {msg.role === 'assistant' && msg.confirmationPrompt && (
                  <div className="mt-2 w-full max-w-[90%] rounded-md border border-amber-400 bg-amber-50 p-3 text-xs text-amber-900">
                    {promptKind === 'high_value_above_2000' ? (
                      <>
                        <p className="font-semibold">
                          High-Value Safeguard (&gt; ₹2,000): ₹
                          {String(msg.confirmationPrompt.total_amount ?? '')}
                        </p>
                        <p className="mt-1">
                          Separate explicit confirmation is required before renewing &amp; placing.
                        </p>
                        <button
                          type="button"
                          disabled={streaming}
                          onClick={() => void sendMessage('yes confirm')}
                          className="mt-2 rounded bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-700"
                        >
                          Approve High-Value Order
                        </button>
                      </>
                    ) : promptKind === 'profile_change' ? (
                      <>
                        <p className="font-semibold">Confirm Profile Changes</p>
                        <pre className="mt-1 overflow-x-auto rounded bg-white p-2 font-mono text-[11px] text-slate-800">
                          {JSON.stringify(msg.confirmationPrompt.proposed_changes ?? {}, null, 2)}
                        </pre>
                        <div className="mt-2 flex gap-2">
                          <button
                            type="button"
                            disabled={streaming}
                            onClick={() => void sendMessage('yes confirm')}
                            className="rounded bg-orange-600 px-3 py-1.5 font-semibold text-white hover:bg-orange-700"
                          >
                            Confirm Profile Change
                          </button>
                          <button
                            type="button"
                            disabled={streaming}
                            onClick={() => void sendMessage('cancel')}
                            className="rounded border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700"
                          >
                            Cancel
                          </button>
                        </div>
                      </>
                    ) : (
                      <>
                        <p className="font-semibold">
                          Preview Ready — ₹{String(msg.confirmationPrompt.total_amount ?? '')} ·
                          ETA {String(msg.confirmationPrompt.eta_minutes ?? '')} min
                        </p>
                        <button
                          type="button"
                          disabled={streaming}
                          onClick={() => void sendMessage('yes')}
                          className="mt-2 rounded bg-orange-600 px-3 py-1.5 font-semibold text-white hover:bg-orange-700"
                        >
                          Approve Preview
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {streaming && (
            <div className="flex items-center gap-2 text-xs text-slate-500" role="status">
              <span className="h-2 w-2 animate-pulse rounded-full bg-orange-500" />
              <span>Genie is streaming response...</span>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {error && (
          <div
            role="alert"
            className="mx-4 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-300 bg-red-50 p-2.5 text-xs text-red-800"
          >
            <span>{error}</span>
            {failedPrompt && (
              <button
                type="button"
                disabled={streaming}
                onClick={handleRetry}
                className="rounded border border-red-300 bg-white px-2.5 py-1 font-semibold text-red-800 hover:bg-red-100 disabled:opacity-50"
              >
                Retry
              </button>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex gap-2 border-t border-slate-100 p-3">
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder={`Ask Genie (e.g., show open restaurants in ${user?.city ?? 'your city'}, order D0001)...`}
            aria-label="Message Genie"
            className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={streaming || !inputText.trim()}
            className="rounded-md bg-orange-600 px-4 py-2 text-sm font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
          >
            {streaming ? 'Streaming...' : 'Send'}
          </button>
        </form>
      </div>
    </WorkspaceShell>
  );
}
