import { useNavigate } from 'react-router-dom';
import { useCart } from '../context/CartContext';
import { CheckoutConfirmationCard } from './CheckoutConfirmationCard';

export function LiveCartPanel() {
  const navigate = useNavigate();
  const {
    cart,
    loading,
    error,
    conflict,
    preview,
    renewed,
    confirmationNotice,
    addDish,
    confirmReplaceCart,
    dismissConflict,
    changeQuantity,
    removeDish,
    clearCart,
    startPreview,
    authorizeHighValue,
    submitOrder,
    clearError,
  } = useCart();

  const handlePlaceOrder = async () => {
    const order = await submitOrder();
    if (order) {
      navigate('/orders');
    }
  };

  return (
    <aside
      aria-label="Live Cart Panel"
      className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Live Cart</h2>
          <p className="text-xs text-slate-500">Synced with backend &amp; Genie</p>
        </div>
        {cart.items.length > 0 && (
          <button
            type="button"
            onClick={() => void clearCart()}
            className="text-xs font-medium text-slate-500 hover:text-red-700"
          >
            Clear
          </button>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="mt-3 flex items-start justify-between gap-2 rounded-md border border-red-300 bg-red-50 p-2.5 text-xs text-red-800"
        >
          <span>{error}</span>
          <button type="button" onClick={clearError} className="font-semibold underline">
            Dismiss
          </button>
        </div>
      )}

      {confirmationNotice && (
        <div className="mt-3 rounded-md border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-800">
          {confirmationNotice}
        </div>
      )}

      {conflict && (
        <div
          role="dialog"
          aria-label="Replace Cart Confirmation"
          className="mt-3 rounded-md border border-amber-400 bg-amber-50 p-3 text-xs text-amber-900"
        >
          <p className="font-semibold">Replace existing cart?</p>
          <p className="mt-1">
            Your cart currently has items from{' '}
            <strong>{conflict.currentRestaurantName ?? conflict.currentRestaurantId}</strong>.
            Adding from <strong>{conflict.newRestaurantName ?? conflict.newRestaurantId}</strong>{' '}
            will replace your existing cart.
          </p>
          <div className="mt-2.5 flex gap-2">
            <button
              type="button"
              onClick={() => void confirmReplaceCart()}
              className="rounded bg-orange-600 px-2.5 py-1.5 font-semibold text-white hover:bg-orange-700"
            >
              Replace Cart
            </button>
            <button
              type="button"
              onClick={dismissConflict}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
            >
              Keep Existing
            </button>
          </div>
        </div>
      )}

      {cart.items.length === 0 ? (
        <p className="py-6 text-center text-xs text-slate-500">
          Your cart is empty. Add safe dishes from a menu or ask Genie.
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-800">{cart.restaurant_name}</span>
            <span className="font-mono text-slate-500">{cart.restaurant_id}</span>
          </div>

          <ul className="divide-y divide-slate-100">
            {cart.items.map((item) => (
              <li key={item.dish_id} className="flex items-center justify-between gap-2 py-2">
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-slate-900">{item.name}</p>
                  <p className="text-[11px] text-slate-500">
                    <span className="font-mono">{item.dish_id}</span> ·{' '}
                    <span className="tabular-nums">₹{item.unit_price}</span> each
                  </p>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    aria-label={`Decrease quantity for ${item.name}`}
                    onClick={() => void changeQuantity(item.dish_id, item.quantity - 1)}
                    className="h-6 w-6 rounded border border-slate-300 text-xs font-bold text-slate-700 hover:bg-slate-100"
                  >
                    -
                  </button>
                  <span className="w-5 text-center text-xs font-semibold tabular-nums">
                    {item.quantity}
                  </span>
                  <button
                    type="button"
                    aria-label={`Increase quantity for ${item.name}`}
                    onClick={() => void addDish(item.dish_id, 1, false)}
                    className="h-6 w-6 rounded border border-slate-300 text-xs font-bold text-slate-700 hover:bg-slate-100"
                  >
                    +
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove ${item.name}`}
                    onClick={() => void removeDish(item.dish_id)}
                    className="ml-1 text-[11px] text-slate-400 hover:text-red-700"
                  >
                    ✕
                  </button>
                </div>
              </li>
            ))}
          </ul>

          <div className="space-y-1 border-t border-slate-200 pt-2 text-xs text-slate-600">
            <div className="flex justify-between">
              <span>Max prep / Est. ETA</span>
              <span className="tabular-nums">
                {cart.max_prep_minutes ?? '-'} min / {cart.estimated_eta_minutes ?? '-'} min
              </span>
            </div>
            <div className="flex justify-between">
              <span>Subtotal</span>
              <span className="tabular-nums font-medium text-slate-800">₹{cart.total_amount}</span>
            </div>
            <div className="flex justify-between">
              <span>Delivery</span>
              <span className="font-medium text-green-700">₹0 (Free)</span>
            </div>
            <div className="flex justify-between border-t border-slate-100 pt-1 text-sm font-bold text-slate-900">
              <span>Total</span>
              <span className="tabular-nums">₹{cart.total_amount}</span>
            </div>
          </div>

          {!preview && (
            <button
              type="button"
              disabled={loading}
              onClick={() => void startPreview()}
              className="w-full rounded-md bg-orange-600 px-3 py-2 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
            >
              Preview Order
            </button>
          )}

          {preview && (
            <CheckoutConfirmationCard
              preview={preview}
              renewed={renewed}
              busy={loading}
              onAuthorizeHighValue={() => void authorizeHighValue()}
              onConfirmOrder={() => void handlePlaceOrder()}
              onRerunPreview={() => void startPreview()}
            />
          )}
        </div>
      )}
    </aside>
  );
}
