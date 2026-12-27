import { useEffect, useState, type FormEvent } from 'react';
import { WorkspaceShell } from '../components/WorkspaceShell';
import { useAuth } from '../context/AuthContext';
import { useCart } from '../context/CartContext';
import type { DietType } from '../types/api';

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const ALLERGENS = ['peanut', 'tree_nut', 'dairy', 'gluten', 'soy', 'egg', 'shellfish'];

export function ProfilePage() {
  const { user, saveProfile } = useAuth();
  const { invalidateCheckoutUi } = useCart();

  const [diet, setDiet] = useState<DietType>(user?.diet ?? 'veg');
  const [allergens, setAllergens] = useState<string[]>(user?.allergens ?? []);
  const [city, setCity] = useState(user?.city ?? 'Bengaluru');
  const [budgetText, setBudgetText] = useState<string>(
    user?.budget !== null && user?.budget !== undefined ? String(user.budget) : '',
  );
  const [deliveryAddress, setDeliveryAddress] = useState(user?.delivery_address ?? '');
  const [deliveryLat, setDeliveryLat] = useState(
    user?.delivery_lat !== null && user?.delivery_lat !== undefined
      ? String(user.delivery_lat)
      : '',
  );
  const [deliveryLng, setDeliveryLng] = useState(
    user?.delivery_lng !== null && user?.delivery_lng !== undefined
      ? String(user.delivery_lng)
      : '',
  );
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [showSavedToast, setShowSavedToast] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!showSavedToast) {
      return;
    }
    const timerId = window.setTimeout(() => setShowSavedToast(false), 4000);
    return () => window.clearTimeout(timerId);
  }, [showSavedToast]);

  useEffect(() => {
    if (!user) {
      return;
    }
    setDiet(user.diet);
    setAllergens(user.allergens);
    setCity(user.city);
    setBudgetText(user.budget !== null ? String(user.budget) : '');
    setDeliveryAddress(user.delivery_address ?? '');
    setDeliveryLat(user.delivery_lat !== null ? String(user.delivery_lat) : '');
    setDeliveryLng(user.delivery_lng !== null ? String(user.delivery_lng) : '');
  }, [user]);

  const toggleAllergen = (alg: string) => {
    setAllergens((prev) =>
      prev.includes(alg) ? prev.filter((item) => item !== alg) : [...prev, alg],
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSavedMsg(null);
    setShowSavedToast(false);

    let budget: number | null = null;
    if (budgetText.trim() !== '') {
      budget = Number(budgetText.trim());
      if (!Number.isFinite(budget) || !Number.isInteger(budget) || budget <= 0) {
        setError('Budget must be strictly greater than 0 INR, or left blank for null.');
        return;
      }
    }

    const latTrim = deliveryLat.trim();
    const lngTrim = deliveryLng.trim();
    if ((latTrim === '') !== (lngTrim === '')) {
      setError('Provide both delivery latitude and longitude together, or leave both blank.');
      return;
    }

    const parsedLat = latTrim === '' ? null : Number(latTrim);
    const parsedLng = lngTrim === '' ? null : Number(lngTrim);
    if (
      (parsedLat !== null && !Number.isFinite(parsedLat)) ||
      (parsedLng !== null && !Number.isFinite(parsedLng))
    ) {
      setError('Coordinates must be valid numbers.');
      return;
    }
    if (parsedLat !== null && (parsedLat < -90 || parsedLat > 90)) {
      setError('Delivery latitude must be between -90 and 90.');
      return;
    }
    if (parsedLng !== null && (parsedLng < -180 || parsedLng > 180)) {
      setError('Delivery longitude must be between -180 and 180.');
      return;
    }

    setSaving(true);
    try {
      const updated = await saveProfile({
        diet,
        allergens,
        city,
        budget,
        delivery_address: deliveryAddress.trim() || null,
        delivery_lat: parsedLat,
        delivery_lng: parsedLng,
      });
      if (updated.confirmations_invalidated) {
        invalidateCheckoutUi('Profile changed — any previous order confirmations were invalidated.');
      }
      setSavedMsg(
        updated.confirmations_invalidated
          ? 'Saved: Profile preferences updated. Previous preview confirmations were invalidated.'
          : 'Saved: Profile preferences updated.',
      );
      setShowSavedToast(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save profile.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <WorkspaceShell showCart={false}>
      <div className="mx-auto max-w-2xl rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-lg font-bold text-slate-900">Profile &amp; Safety Preferences</h1>
        <p className="mt-1 text-xs text-slate-600">
          Persisted across sessions and enforced server-side on discovery, cart, preview, and
          orders.
        </p>

        {user?.using_city_centroid_fallback && (
          <div className="mt-3 rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900">
            Using documented <strong>{user.city}</strong> city-centroid coordinates (
            <span className="tabular-nums">
              {user.resolved_lat?.toFixed(4)}, {user.resolved_lng?.toFixed(4)}
            </span>
            ) for ETA calculations because custom coordinates are blank.
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        {savedMsg && (
          <div
            role="status"
            className="mt-3 rounded-md border border-green-300 bg-green-50 p-3 text-xs font-medium text-green-800"
          >
            {savedMsg}
          </div>
        )}

        <form noValidate onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block text-xs font-medium text-slate-700">
              Diet
              <select
                value={diet}
                onChange={(e) => setDiet(e.target.value as DietType)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
              >
                <option value="veg">veg</option>
                <option value="jain">jain</option>
                <option value="eggetarian">eggetarian</option>
                <option value="nonveg">nonveg</option>
              </select>
            </label>

            <label className="block text-xs font-medium text-slate-700">
              City
              <select
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <fieldset>
            <legend className="text-xs font-medium text-slate-700">
              Declared Allergens (checked independently of diet)
            </legend>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {ALLERGENS.map((alg) => {
                const checked = allergens.includes(alg);
                return (
                  <label
                    key={alg}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium ${
                      checked
                        ? 'border-red-300 bg-red-100 text-red-800'
                        : 'border-slate-200 bg-slate-50 text-slate-700'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleAllergen(alg)}
                      className="sr-only"
                    />
                    {alg}
                  </label>
                );
              })}
            </div>
          </fieldset>

          <label className="block text-xs font-medium text-slate-700">
            Budget (INR, leave blank for null / no cap)
            <input
              type="number"
              min={1}
              step={1}
              value={budgetText}
              onChange={(e) => setBudgetText(e.target.value)}
              placeholder="Blank = null"
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm tabular-nums text-slate-900"
            />
          </label>

          <label className="block text-xs font-medium text-slate-700">
            Delivery Address
            <input
              type="text"
              value={deliveryAddress}
              onChange={(e) => setDeliveryAddress(e.target.value)}
              placeholder="Street, apartment, landmark..."
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
            />
          </label>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block text-xs font-medium text-slate-700">
              Delivery Latitude (optional, -90 to 90)
              <input
                type="number"
                step="any"
                min={-90}
                max={90}
                value={deliveryLat}
                onChange={(e) => setDeliveryLat(e.target.value)}
                placeholder="e.g. 12.9716"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm tabular-nums text-slate-900"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Delivery Longitude (optional, -180 to 180)
              <input
                type="number"
                step="any"
                min={-180}
                max={180}
                value={deliveryLng}
                onChange={(e) => setDeliveryLng(e.target.value)}
                placeholder="e.g. 77.5946"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm tabular-nums text-slate-900"
              />
            </label>
          </div>

          <button
            type="submit"
            disabled={saving}
            className="rounded-md bg-orange-600 px-4 py-2 text-sm font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
          >
            {saving ? 'Saving...' : 'Save Preferences'}
          </button>
        </form>
      </div>

      {showSavedToast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-5 right-5 z-50 flex items-center gap-3 rounded-lg border border-green-300 bg-green-600 px-4 py-2.5 text-xs font-semibold text-white shadow-lg"
        >
          <span>Saved</span>
          <button
            type="button"
            onClick={() => setShowSavedToast(false)}
            aria-label="Dismiss saved notification"
            className="rounded px-1 text-green-100 hover:bg-green-700 hover:text-white"
          >
            ✕
          </button>
        </div>
      )}
    </WorkspaceShell>
  );
}
