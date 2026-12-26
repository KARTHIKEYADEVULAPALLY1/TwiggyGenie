import type { DishItem } from '../types/api';

function vegBadgeClass(vegType: string, jainFriendly: boolean): string {
  if (jainFriendly && vegType === 'veg') {
    return 'bg-teal-100 text-teal-700';
  }
  if (vegType === 'veg') {
    return 'bg-green-100 text-green-700';
  }
  if (vegType === 'egg') {
    return 'bg-amber-100 text-amber-700';
  }
  return 'bg-red-100 text-red-700';
}

export function DishRow({
  dish,
  userAllergens,
  onAdd,
  busy = false,
}: {
  dish: DishItem;
  userAllergens: string[];
  onAdd: (dishId: string) => void;
  busy?: boolean;
}) {
  const userAllergenSet = new Set(userAllergens.map((a) => a.toLowerCase()));
  const blocked = !dish.is_safe_for_user;

  return (
    <div
      className={`flex flex-col justify-between gap-3 rounded-lg border p-4 sm:flex-row sm:items-center ${
        blocked ? 'border-red-300 bg-red-50/50' : 'border-slate-200 bg-white'
      }`}
    >
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-700">
            {dish.id}
          </span>
          <h3 className="text-sm font-semibold text-slate-900">{dish.name}</h3>
          <span
            className={`rounded-full px-2 py-0.5 text-xs font-semibold uppercase ${vegBadgeClass(
              dish.veg_type,
              dish.jain_friendly,
            )}`}
          >
            {dish.jain_friendly && dish.veg_type === 'veg' ? 'jain · veg' : dish.veg_type}
          </span>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs tabular-nums text-slate-700">
            Spice {dish.spice_level}/5
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span className="tabular-nums font-semibold text-slate-900">₹{dish.price}</span>
          <span>·</span>
          <span className="tabular-nums">Prep {dish.prep_minutes} min</span>
          <span>·</span>
          <span className="tabular-nums">ETA ~{dish.estimated_eta_minutes} min</span>
          <span>·</span>
          <span className="tabular-nums">Rating {dish.rating.toFixed(1)}</span>
        </div>

        {dish.allergens.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <span className="text-xs text-slate-500">Allergens:</span>
            {dish.allergens.map((alg) => {
              const matched = userAllergenSet.has(alg.toLowerCase());
              return (
                <span
                  key={alg}
                  className={`rounded px-1.5 py-0.5 text-xs font-medium ${
                    matched
                      ? 'border border-red-300 bg-red-100 text-red-800'
                      : 'bg-slate-100 text-slate-700'
                  }`}
                >
                  {alg}
                </span>
              );
            })}
          </div>
        )}

        {blocked && dish.blocked_reasons.length > 0 && (
          <p className="text-xs font-medium text-red-800">
            Blocked: {dish.blocked_reasons.join(', ')}
          </p>
        )}
      </div>

      <div className="shrink-0">
        <button
          type="button"
          disabled={blocked || busy}
          onClick={() => onAdd(dish.id)}
          title={blocked ? dish.blocked_reasons.join(', ') : `Add ${dish.name}`}
          className={`rounded-md px-3.5 py-2 text-xs font-semibold ${
            blocked
              ? 'cursor-not-allowed border border-red-300 bg-red-100 text-red-800'
              : 'bg-orange-600 text-white hover:bg-orange-700 disabled:opacity-50'
          }`}
        >
          {blocked ? 'Unavailable' : 'Add to Cart'}
        </button>
      </div>
    </div>
  );
}
