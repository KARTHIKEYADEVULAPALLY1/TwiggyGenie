import type { RestaurantFilterParams } from '../api/client';
import type { DietType } from '../types/api';

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const CUISINES = [
  'South Indian',
  'North Indian',
  'Biryani',
  'Chinese',
  'Street Food',
  'Desserts',
  'Healthy',
  'Seafood',
  'Cafe',
  'Fast Food',
];

interface FilterBarProps {
  filters: RestaurantFilterParams;
  onChange: (next: RestaurantFilterParams) => void;
  onReset: () => void;
}

export function FilterBar({ filters, onChange, onReset }: FilterBarProps) {
  return (
    <section
      aria-label="Restaurant Filters"
      className="rounded-lg border border-slate-200 bg-white p-4"
    >
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-slate-900">Server-Backed Discovery Filters</h2>
        <button
          type="button"
          onClick={onReset}
          className="text-xs font-medium text-orange-600 hover:text-orange-700"
        >
          Reset Filters
        </button>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block text-xs font-medium text-slate-600">
          Search
          <input
            type="text"
            value={filters.q ?? ''}
            onChange={(e) => onChange({ ...filters, q: e.target.value || undefined })}
            placeholder="Name or cuisine..."
            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          />
        </label>

        <label className="block text-xs font-medium text-slate-600">
          City
          <select
            value={filters.city ?? ''}
            onChange={(e) => onChange({ ...filters, city: e.target.value || undefined })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          >
            <option value="">All cities</option>
            {CITIES.map((city) => (
              <option key={city} value={city}>
                {city}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Cuisine
          <select
            value={filters.cuisine ?? ''}
            onChange={(e) => onChange({ ...filters, cuisine: e.target.value || undefined })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          >
            <option value="">All cuisines</option>
            {CUISINES.map((cuisine) => (
              <option key={cuisine} value={cuisine}>
                {cuisine}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Diet Filter
          <select
            value={filters.diet ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                diet: (e.target.value as DietType) || undefined,
              })
            }
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          >
            <option value="">Profile default</option>
            <option value="veg">Veg</option>
            <option value="jain">Jain</option>
            <option value="eggetarian">Eggetarian</option>
            <option value="nonveg">Non-Veg</option>
          </select>
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Price Band (1-3)
          <select
            value={filters.price_band ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                price_band: e.target.value ? Number(e.target.value) : undefined,
              })
            }
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
          >
            <option value="">Any price band</option>
            <option value="1">1 (₹)</option>
            <option value="2">2 (₹₹)</option>
            <option value="3">3 (₹₹₹)</option>
          </select>
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Max Dish Price (₹)
          <input
            type="number"
            min={1}
            value={filters.max_price ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                max_price: e.target.value ? Number(e.target.value) : undefined,
              })
            }
            placeholder="e.g. 300"
            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm tabular-nums text-slate-900 focus:border-orange-500 focus:outline-none"
          />
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Min Rating
          <input
            type="number"
            min={0}
            max={5}
            step={0.1}
            value={filters.min_rating ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                min_rating: e.target.value ? Number(e.target.value) : undefined,
              })
            }
            placeholder="e.g. 4.0"
            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm tabular-nums text-slate-900 focus:border-orange-500 focus:outline-none"
          />
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Max ETA (mins)
          <input
            type="number"
            min={1}
            value={filters.max_eta_minutes ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                max_eta_minutes: e.target.value ? Number(e.target.value) : undefined,
              })
            }
            placeholder="e.g. 35"
            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm tabular-nums text-slate-900 focus:border-orange-500 focus:outline-none"
          />
        </label>

        <label className="block text-xs font-medium text-slate-600">
          Max Spice (0-5)
          <select
            value={filters.max_spice ?? ''}
            onChange={(e) =>
              onChange({
                ...filters,
                max_spice: e.target.value !== '' ? Number(e.target.value) : undefined,
              })
            }
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm tabular-nums text-slate-900 focus:border-orange-500 focus:outline-none"
          >
            <option value="">Any spice</option>
            {[0, 1, 2, 3, 4, 5].map((lvl) => (
              <option key={lvl} value={lvl}>
                {lvl} {lvl === 0 ? '(No spice)' : ''}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center gap-2 pt-5 text-xs font-medium text-slate-700">
          <input
            type="checkbox"
            checked={filters.is_open ?? false}
            onChange={(e) =>
              onChange({
                ...filters,
                is_open: e.target.checked ? true : undefined,
              })
            }
            className="h-4 w-4 rounded border-slate-300 text-orange-600 focus:ring-orange-500"
          />
          Open restaurants only
        </label>
      </div>
    </section>
  );
}
