import { useEffect, useState } from 'react';
import type { PreviewOrderResponse, RenewConfirmationResponse } from '../types/api';

interface CheckoutConfirmationCardProps {
  preview: PreviewOrderResponse;
  renewed: RenewConfirmationResponse | null;
  busy?: boolean;
  onAuthorizeHighValue: () => void;
  onConfirmOrder: () => void;
  onRerunPreview: () => void;
}

export function CheckoutConfirmationCard({
  preview,
  renewed,
  busy = false,
  onAuthorizeHighValue,
  onConfirmOrder,
  onRerunPreview,
}: CheckoutConfirmationCardProps) {
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const expiresMs = Date.parse(preview.expires_at);
  const remainingSec = Number.isNaN(expiresMs)
    ? 600
    : Math.max(0, Math.floor((expiresMs - nowMs) / 1000));
  const isExpired = remainingSec <= 0;
  const mins = Math.floor(remainingSec / 60);
  const secs = remainingSec % 60;
  const isHighValue = preview.requires_additional_confirmation || preview.total_amount > 2000;

  return (
    <section
      aria-label="Order Preview Confirmation"
      className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3.5"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-700">
          Order Preview
        </h3>
        <span
          className={`rounded-full px-2 py-0.5 text-xs font-medium tabular-nums ${
            isExpired ? 'bg-red-100 text-red-800' : 'bg-slate-200 text-slate-700'
          }`}
        >
          {isExpired ? 'Expired' : `Expires in ${mins}:${String(secs).padStart(2, '0')}`}
        </span>
      </div>

      <p className="mt-1 text-xs font-medium text-slate-800">
        {preview.restaurant_name} ({preview.restaurant_id})
      </p>
      <p className="text-xs text-slate-600">
        Delivery: {preview.delivery_address || 'City-centroid fallback'}
      </p>

      <ul className="mt-2 space-y-1 border-y border-slate-200 py-2 text-xs">
        {preview.items.map((line) => (
          <li key={line.dish_id} className="flex items-center justify-between gap-2">
            <span className="text-slate-700">
              {line.quantity}x {line.name}{' '}
              <span className="font-mono text-[11px] text-slate-500">({line.dish_id})</span>
            </span>
            <span className="tabular-nums font-medium text-slate-900">₹{line.line_total}</span>
          </li>
        ))}
      </ul>

      <div className="mt-2 space-y-1 text-xs text-slate-600">
        <div className="flex items-center justify-between">
          <span>Prep max: {preview.max_prep_minutes} min · Delivery ETA</span>
          <span className="tabular-nums font-semibold text-slate-900">
            {preview.eta_minutes} min
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span>Subtotal</span>
          <span className="tabular-nums font-medium text-slate-800">
            ₹{preview.total_amount}
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span>Delivery</span>
          <span className="font-medium text-green-700">₹0 (Free)</span>
        </div>
        <div className="flex items-center justify-between border-t border-slate-200 pt-1 text-sm font-bold text-slate-900">
          <span>Total</span>
          <span className="tabular-nums">₹{preview.total_amount}</span>
        </div>
      </div>

      {isExpired ? (
        <div className="mt-3 rounded-md border border-red-300 bg-red-50 p-2.5 text-xs text-red-800">
          <p className="font-medium">
            Preview confirmation expired (10-minute TTL). Run a fresh preview before placing.
          </p>
          <button
            type="button"
            onClick={onRerunPreview}
            disabled={busy}
            className="mt-2 rounded bg-red-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-800"
          >
            Re-run Preview
          </button>
        </div>
      ) : isHighValue ? (
        <div className="mt-3 space-y-2 rounded-md border border-amber-500 bg-amber-50 p-2.5 text-xs text-amber-800">
          <p className="font-semibold">
            High-Value Order (&gt; ₹2,000): ₹{preview.total_amount} requires separate confirmation.
          </p>
          {!renewed ? (
            <button
              type="button"
              disabled={busy}
              onClick={onAuthorizeHighValue}
              className="w-full rounded-md bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
            >
              Authorize High-Value Order (₹{preview.total_amount})
            </button>
          ) : (
            <div className="space-y-2">
              <p className="font-medium text-green-800">
                High-value renewal authorized. Ready to place order.
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={onConfirmOrder}
                className="w-full rounded-md bg-orange-600 px-3 py-2 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
              >
                Place High-Value Order (₹{preview.total_amount})
              </button>
            </div>
          )}
        </div>
      ) : (
        <button
          type="button"
          disabled={busy}
          onClick={onConfirmOrder}
          className="mt-3 w-full rounded-md bg-orange-600 px-3 py-2 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
        >
          Confirm &amp; Place Order (₹{preview.total_amount})
        </button>
      )}
    </section>
  );
}
