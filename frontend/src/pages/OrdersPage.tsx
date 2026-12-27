import { useCallback, useEffect, useRef, useState } from 'react';
import { cancelOrderApi, fetchOrdersApi, fetchRestaurants } from '../api/client';
import { subscribeOrderEvents } from '../api/sse';
import { OrderTimelineCard } from '../components/OrderTimelineCard';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import type { OrderRecord } from '../types/api';

export function OrdersPage() {
  const { token } = useAuth();
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [restaurantNames, setRestaurantNames] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [sseConnected, setSseConnected] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const hasSseUpdateRef = useRef(false);

  const loadOrders = useCallback(async () => {
    if (!token) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await fetchOrdersApi(token);
      if (!hasSseUpdateRef.current) {
        setOrders(res.orders);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load orders.');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadOrders();
  }, [loadOrders]);

  useEffect(() => {
    if (!token) {
      return;
    }
    let active = true;
    void fetchRestaurants(token, { respect_profile: false, limit: 120 })
      .then((res) => {
        if (!active || !Array.isArray(res.restaurants)) {
          return;
        }
        const map: Record<string, string> = {};
        for (const r of res.restaurants) {
          map[r.id] = r.name;
        }
        setRestaurantNames(map);
      })
      .catch(() => {
        // Non-critical lookup: fall back to restaurant_id if catalog lookup is unavailable
      });
    return () => {
      active = false;
    };
  }, [token]);

  useEffect(() => {
    if (!token) {
      return;
    }
    const controller = new AbortController();
    setSseConnected(true);

    subscribeOrderEvents(
      token,
      {
        onSnapshot: (snap) => {
          setSseConnected(true);
          setLoading(false);
          if (!hasSseUpdateRef.current && Array.isArray(snap.orders)) {
            setOrders(snap.orders);
          }
        },
        onOrderStatus: (update) => {
          hasSseUpdateRef.current = true;
          setSseConnected(true);
          setLoading(false);
          setOrders((prev) =>
            prev.map((order) =>
              order.order_id === update.order_id
                ? {
                    ...order,
                    status: update.status,
                    eta_minutes: update.eta_minutes,
                    status_updated_at: update.updated_at ?? new Date().toISOString(),
                    is_simulated_tracking: update.simulated,
                  }
                : order,
            ),
          );
        },
        onError: () => {
          setSseConnected(false);
        },
      },
      controller.signal,
    );

    return () => controller.abort();
  }, [token]);

  const handleCancel = async (orderId: string) => {
    if (!token) {
      return;
    }
    setError(null);
    setCancellingId(orderId);
    try {
      const updated = await cancelOrderApi(token, orderId);
      setOrders((prev) => prev.map((o) => (o.order_id === orderId ? updated : o)));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel order.');
    } finally {
      setCancellingId(null);
    }
  };

  return (
    <WorkspaceShell showCart={false}>
      <div className="space-y-4">
        <header className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-bold text-slate-900">Orders &amp; Live Tracking</h1>
            <p className="text-xs text-slate-600">
              Simulated status updates (not real GPS) streamed live via authenticated SSE.
            </p>
          </div>
          <span
            className={`rounded-full px-3 py-1 text-xs font-semibold ${
              sseConnected ? 'bg-green-100 text-green-700' : 'bg-slate-200 text-slate-600'
            }`}
          >
            {sseConnected ? 'Live SSE Active' : 'SSE Disconnected'}
          </span>
        </header>

        {error && (
          <div
            role="alert"
            className="rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        {loading ? (
          <div className="space-y-3">
            {[1, 2].map((n) => (
              <div key={n} className="h-32 animate-pulse rounded-lg bg-white p-4" />
            ))}
          </div>
        ) : orders.length === 0 ? (
          <div className="rounded-lg border border-slate-200 bg-white p-8 text-center text-xs text-slate-500">
            No orders placed yet.
          </div>
        ) : (
          <div aria-live="polite" className="space-y-4">
            {orders.map((order) => (
              <OrderTimelineCard
                key={order.order_id}
                order={order}
                restaurantName={restaurantNames[order.restaurant_id]}
                cancelling={cancellingId === order.order_id}
                onCancel={(id) => void handleCancel(id)}
              />
            ))}
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
