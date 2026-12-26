import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { fetchRestaurantMenu } from '../api/client';
import { DishRow } from '../components/DishRow';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import { useCart } from '../context/CartContext';
import type { DishItem, RestaurantSummary } from '../types/api';

export function MenuPage() {
  const { id } = useParams<{ id: string }>();
  const { token, user } = useAuth();
  const { addDish, loading: cartBusy } = useCart();

  const [restaurant, setRestaurant] = useState<RestaurantSummary | null>(null);
  const [dishes, setDishes] = useState<DishItem[]>([]);
  const [safeOnly, setSafeOnly] = useState(false);
  const [maxPrice, setMaxPrice] = useState<string>('');
  const [maxSpice, setMaxSpice] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadMenu = useCallback(async () => {
    if (!token || !id) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await fetchRestaurantMenu(token, id, {
        safe_only: safeOnly,
        max_price: maxPrice ? Number(maxPrice) : undefined,
        max_spice: maxSpice !== '' ? Number(maxSpice) : undefined,
      });
      setRestaurant(res.restaurant);
      setDishes(res.dishes);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load menu.');
    } finally {
      setLoading(false);
    }
  }, [id, maxPrice, maxSpice, safeOnly, token]);

  useEffect(() => {
    void loadMenu();
  }, [loadMenu]);

  return (
    <WorkspaceShell>
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <Link to="/discover" className="text-xs font-semibold text-orange-600 hover:text-orange-700">
            ← Back to Discover
          </Link>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        {restaurant && (
          <header className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                    {restaurant.id}
                  </span>
                  <span className="text-xs text-slate-500">
                    {restaurant.city} · {restaurant.cuisine}
                  </span>
                </div>
                <h1 className="mt-1 text-lg font-bold text-slate-900">{restaurant.name}</h1>
              </div>

              <span
                className={`rounded-full px-3 py-1 text-xs font-semibold ${
                  restaurant.is_open
                    ? 'bg-green-100 text-green-700'
                    : 'border border-red-300 bg-red-50 text-red-800'
                }`}
              >
                {restaurant.is_open ? 'Open' : 'Closed — Not accepting orders'}
              </span>
            </div>

            <p className="mt-2 text-xs text-slate-600" data-untrusted="true">
              {restaurant.description}
            </p>
            <p className="mt-2 text-xs text-slate-500">
              Rating <strong className="tabular-nums">{restaurant.rating.toFixed(1)}</strong> ·
              Hours {restaurant.open_hours}
            </p>
          </header>
        )}

        <div className="flex flex-wrap items-center gap-4 rounded-lg border border-slate-200 bg-white p-3 text-xs">
          <label className="inline-flex items-center gap-2 font-medium text-slate-700">
            <input
              type="checkbox"
              checked={safeOnly}
              onChange={(e) => setSafeOnly(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-orange-600"
            />
            Safe dishes only
          </label>

          <label className="inline-flex items-center gap-2 font-medium text-slate-700">
            Max Price (₹)
            <input
              type="number"
              min={1}
              value={maxPrice}
              onChange={(e) => setMaxPrice(e.target.value)}
              placeholder="Any"
              className="w-24 rounded border border-slate-300 px-2 py-1 text-xs tabular-nums"
            />
          </label>

          <label className="inline-flex items-center gap-2 font-medium text-slate-700">
            Max Spice
            <select
              value={maxSpice}
              onChange={(e) => setMaxSpice(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs tabular-nums"
            >
              <option value="">Any (0-5)</option>
              {[0, 1, 2, 3, 4, 5].map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          </label>
        </div>

        {loading ? (
          <div className="space-y-3">
            {[1, 2, 3].map((n) => (
              <div key={n} className="h-24 animate-pulse rounded-lg bg-white p-4" />
            ))}
          </div>
        ) : dishes.length === 0 ? (
          <div className="rounded-lg border border-slate-200 bg-white p-6 text-center text-xs text-slate-600">
            No dishes match these menu filters.
          </div>
        ) : (
          <div className="space-y-3">
            {dishes.map((dish) => (
              <DishRow
                key={dish.id}
                dish={dish}
                userAllergens={user?.allergens ?? []}
                busy={cartBusy}
                onAdd={(dishId) => void addDish(dishId, 1, false)}
              />
            ))}
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
