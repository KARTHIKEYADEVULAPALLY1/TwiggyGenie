import { useEffect, useRef, useState, type FormEvent } from 'react';
import { fetchGenieHistoryApi } from '../api/client';
import { streamGenieChat } from '../api/sse';
import { ToolTraceList } from '../components/ToolTraceList';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import { useCart } from '../context/CartContext';
import type { ToolTraceItem } from '../types/api';
import { redactUiObject, redactUiText } from '../utils/redaction';

interface UiChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  traces: ToolTraceItem[];
  confirmationPrompt?: Record<string, unknown> | null;
}

export function GeniePage() {
  const { token, user, refreshProfile } = useAuth();
  const { applyCartSync, refreshCart } = useCart();

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [inputText, setInputText] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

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
            content: redactUiText(m.content),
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

  const sendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!token || !trimmed || streaming) {
      return;
    }
    setError(null);
    setInputText('');

    const userMsgId = `u-${Date.now()}`;
    const assistantMsgId = `a-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: 'user', content: redactUiText(trimmed), traces: [] },
      { id: assistantMsgId, role: 'assistant', content: '', traces: [], confirmationPrompt: null },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);

    try {
      await streamGenieChat(
        token,
        { message: trimmed, session_id: sessionId },
        {
          onSession: (sid) => setSessionId(sid),
          onDelta: (chunk) => {
            const safeChunk = redactUiText(chunk);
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
        setError(err instanceof Error ? err.message : 'Genie stream failed.');
      }
    } finally {
      setStreaming(false);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendMessage(inputText);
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
            {sessionId && (
              <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                Session {sessionId.slice(0, 8)}
              </span>
            )}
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
          aria-live="polite"
          className="min-h-[360px] max-h-[540px] space-y-4 overflow-y-auto p-4"
        >
          {messages.length === 0 && (
            <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
              Ask Genie to find safe restaurants, inspect menus, add dishes, preview your order,
              or track deliveries.
            </div>
          )}

          {messages.map((msg) => {
            const promptKind = msg.confirmationPrompt?.kind;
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
                  <p className="whitespace-pre-wrap">{msg.content || (streaming ? '...' : '')}</p>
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
        </div>

        {error && (
          <div
            role="alert"
            className="mx-4 mb-3 rounded-md border border-red-300 bg-red-50 p-2.5 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex gap-2 border-t border-slate-100 p-3">
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder="Ask Genie (e.g., show open restaurants in Bengaluru, order D0001)..."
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
