import type { ToolTraceItem } from '../types/api';
import { redactUiText } from '../utils/redaction';

function statusPill(status: ToolTraceItem['status']): { label: string; className: string } {
  if (status === 'running') {
    return { label: 'Running', className: 'bg-amber-100 text-amber-800' };
  }
  if (status === 'failed') {
    return { label: 'Failed', className: 'border border-red-300 bg-red-100 text-red-800' };
  }
  return { label: 'Succeeded', className: 'bg-green-100 text-green-700' };
}

export function ToolTraceList({ traces }: { traces: ToolTraceItem[] }) {
  if (traces.length === 0) {
    return null;
  }

  return (
    <div className="mt-2 space-y-1.5" aria-label="MCP Tool Trace">
      {traces.map((trace, idx) => {
        const pill = statusPill(trace.status);
        const safeSummary = redactUiText(trace.summary);
        return (
          <div
            key={`${trace.tool_name}-${idx}`}
            className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono font-semibold text-slate-800">{trace.tool_name}</span>
              <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${pill.className}`}>
                {pill.label}
              </span>
            </div>
            <p className="mt-1 text-slate-600">{safeSummary}</p>
            {trace.status === 'failed' && trace.code && (
              <p className="mt-0.5 font-mono text-[11px] text-red-700">{trace.code}</p>
            )}
          </div>
        );
      })}
    </div>
  );
}
