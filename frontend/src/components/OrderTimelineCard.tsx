import type { OrderRecord, OrderStatus } from '../types/api';

const TIMELINE_STEPS: OrderStatus[] = [
  'PLACED',
  'ACCEPTED',
  'PREPARING',
  'OUT_FOR_DELIVERY',
  'DELIVERED',
];

function stepIndex(status: OrderStatus): number {
  return TIMELINE_STEPS.indexOf(status);
}

export function OrderTimelineCard({
  order,
  restaurantName,
  cancelling = false,
  onCancel,
}: {
  order: OrderRecord;
  restaurantName?: string | null;
  cancelling?: boolean;
  onCancel: (orderId: string) => void;
}) {
  const canCancel = order.status === 'PLACED' || order.status === 'ACCEPTED';
  const currentIdx = stepIndex(order.status);
  const resolvedRestaurantName = restaurantName ?? order.restaurant_name ?? null;
  const isDelivered = order.status === 'DELIVERED';

  return (
    <article
      aria-label={`Order ${order.order_id}`}
      className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-slate-700">
              {order.order_id}
            </span>
            {resolvedRestaurantName ? (
              <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-800">
                {resolvedRestaurantName}{' '}
                <span className="font-mono text-slate-500">({order.restaurant_id})</span>
              </span>
            ) : (
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                {order.restaurant_id}
              </span>
            )}
            <span className="rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-800">
              Simulated status updates (not real GPS)
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Delivery address: {order.delivery_address || 'City-centroid fallback'}
          </p>
        </div>

        <div className="text-right">
          <p className="text-sm font-bold tabular-nums text-slate-900">₹{order.total_amount}</p>
          {isDelivered ? (
            <p className="text-xs font-semibold text-green-700">Delivered</p>
          ) : order.status === 'CANCELLED' ? (
            <p className="text-xs font-medium text-red-700">Cancelled</p>
          ) : (
            <p className="text-xs tabular-nums text-slate-600">ETA {order.eta_minutes} min</p>
          )}
        </div>
      </div>

      {order.status === 'CANCELLED' ? (
        <div className="mt-3 rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs font-semibold text-red-800">
          Status: CANCELLED
        </div>
      ) : (
        <ol className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
          {TIMELINE_STEPS.map((step, idx) => {
            const reached = currentIdx >= idx;
            return (
              <li
                key={step}
                className={`rounded-md border px-2 py-1.5 text-center text-[11px] font-semibold ${
                  reached
                    ? 'border-orange-300 bg-orange-50 text-orange-800'
                    : 'border-slate-200 bg-slate-50 text-slate-400'
                }`}
              >
                {step}
              </li>
            );
          })}
        </ol>
      )}

      <ul className="mt-3 space-y-1 text-xs text-slate-700">
        {order.items.map((item) => (
          <li key={item.dish_id} className="flex justify-between">
            <span>
              {item.quantity}x {item.dish_name}{' '}
              <span className="font-mono text-[11px] text-slate-500">({item.dish_id})</span>
            </span>
            <span className="tabular-nums">₹{item.unit_price * item.quantity}</span>
          </li>
        ))}
      </ul>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3">
        <span className="text-[11px] text-slate-500">
          Updated {new Date(order.status_updated_at).toLocaleTimeString()}
        </span>

        <button
          type="button"
          disabled={!canCancel || cancelling}
          onClick={() => onCancel(order.order_id)}
          title={
            canCancel
              ? 'Cancel this order'
              : `Cannot cancel order once status is ${order.status}`
          }
          className={`rounded-md px-3 py-1.5 text-xs font-semibold ${
            canCancel
              ? 'border border-red-300 bg-red-50 text-red-800 hover:bg-red-100 disabled:opacity-50'
              : 'cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400'
          }`}
        >
          {cancelling ? 'Cancelling...' : canCancel ? 'Cancel Order' : `Locked (${order.status})`}
        </button>
      </div>
    </article>
  );
}
