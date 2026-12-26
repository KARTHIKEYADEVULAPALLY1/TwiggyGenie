import { Link } from 'react-router-dom';
import type { RestaurantSummary } from '../types/api';

export function RestaurantCard({ restaurant }: { restaurant: RestaurantSummary }) {
  const priceBandLabel = '₹'.repeat(Math.min(Math.max(restaurant.price_band, 1), 3));

  return (
    <article className="flex flex-col justify-between rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition hover:border-slate-300">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                {restaurant.id}
              </span>
              <span className="text-xs font-medium text-slate-500">{restaurant.city}</span>
            </div>
            <h3 className="mt-1 text-base font-semibold text-slate-900">{restaurant.name}</h3>
            <p className="text-xs text-slate-600">
              {restaurant.cuisine} ·{' '}
              <span className="tabular-nums font-medium">{priceBandLabel}</span> · Rating{' '}
              <span className="tabular-nums font-semibold text-slate-800">
                {restaurant.rating.toFixed(1)}
              </span>
            </p>
          </div>

          <span
            className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-semibold ${
              restaurant.is_open
                ? 'bg-green-100 text-green-700'
                : 'border border-red-300 bg-red-50 text-red-800'
            }`}
          >
            {restaurant.is_open ? 'Open' : 'Closed — Not accepting orders'}
          </span>
        </div>

        {/* Untrusted catalog description rendered strictly as escaped plain JSX text */}
        <p className="mt-2 line-clamp-2 text-xs text-slate-600" data-untrusted="true">
          {restaurant.description}
        </p>
      </div>

      <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3">
        <div className="flex items-center gap-3 text-xs text-slate-600">
          {restaurant.eta_min_minutes !== null && (
            <span className="tabular-nums font-medium">
              From {restaurant.eta_min_minutes} min
            </span>
          )}
          {restaurant.matching_dish_count !== null && (
            <span className="tabular-nums">
              {restaurant.matching_dish_count} safe dish
              {restaurant.matching_dish_count === 1 ? '' : 'es'}
            </span>
          )}
        </div>

        <Link
          to={`/restaurants/${encodeURIComponent(restaurant.id)}`}
          className="rounded-md bg-orange-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-orange-700"
        >
          View Menu
        </Link>
      </div>
    </article>
  );
}
