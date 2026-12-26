import { useCallback, useEffect, useState } from 'react';
import { fetchRestaurants, type RestaurantFilterParams } from '../api/client';
import { FilterBar } from '../components/FilterBar';
import { RestaurantCard } from '../components/RestaurantCard';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import type { RestaurantSummary } from '../types/api';

export function DiscoverPage() {
  const { token, user } = useAuth();
  const [filters, setFilters] = useState<RestaurantFilterParams>(() => ({
    city: user?.city,
    limit: 40,
  }));
  const [restaurants, setRestaurants] = useState<RestaurantSummary[]>([]);
  const [totalMatched, setTotalMatched] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await fetchRestaurants(token, filters);
      setRestaurants(res.restaurants);
      setTotalMatched(res.total_matched);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load restaurants.');
    } finally {
      setLoading(false);
    }
  }, [filters, token]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleReset = () => {
    setFilters({ city: user?.city, limit: 40 });
  };

  return (
    <WorkspaceShell>
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-bold text-slate-900">Discover Restaurants</h1>
            <p className="text-xs text-slate-600">
              Showing restaurants with safe dishes matching your backend profile ({user?.diet}).
            </p>
          </div>
          <span className="text-xs font-medium tabular-nums text-slate-600">
            {totalMatched} matching restaurant{totalMatched === 1 ? '' : 's'}
          </span>
        </div>

        <FilterBar filters={filters} onChange={setFilters} onReset={handleReset} />

        {error && (
          <div
            role="alert"
            className="rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        {loading ? (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {[1, 2, 3, 4].map((n) => (
              <div
                key={n}
                className="h-36 animate-pulse rounded-lg border border-slate-200 bg-white p-4"
              />
            ))}
          </div>
        ) : restaurants.length === 0 ? (
          <div className="rounded-lg border border-slate-200 bg-white p-8 text-center">
            <p className="text-sm font-medium text-slate-700">
              No restaurants match the selected filters and your safety constraints.
            </p>
            <button
              type="button"
              onClick={handleReset}
              className="mt-3 rounded-md bg-orange-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-orange-700"
            >
              Reset Filters
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {restaurants.map((restaurant) => (
              <RestaurantCard key={restaurant.id} restaurant={restaurant} />
            ))}
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
