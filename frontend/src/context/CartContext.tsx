import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  addCartItem,
  ApiClientError,
  clearCartApi,
  fetchCart,
  placeOrderApi,
  previewOrderApi,
  removeCartItem,
  renewOrderConfirmationApi,
  updateCartItemQty,
} from '../api/client';
import type {
  CartView,
  OrderRecord,
  PreviewOrderResponse,
  RenewConfirmationResponse,
} from '../types/api';
import { useAuth } from './AuthContext';

export interface CartReplaceConflict {
  dishId: string;
  quantity: number;
  currentRestaurantId: string | null;
  currentRestaurantName: string | null;
  newRestaurantId: string | null;
  newRestaurantName: string | null;
  message: string;
}

const EMPTY_CART: CartView = {
  restaurant_id: null,
  restaurant_name: null,
  items: [],
  total_amount: 0,
  max_prep_minutes: null,
  estimated_eta_minutes: null,
};

interface CartContextValue {
  cart: CartView;
  loading: boolean;
  error: string | null;
  conflict: CartReplaceConflict | null;
  preview: PreviewOrderResponse | null;
  renewed: RenewConfirmationResponse | null;
  confirmationNotice: string | null;
  lastPlacedOrder: OrderRecord | null;
  refreshCart: () => Promise<void>;
  applyCartSync: (synced: CartView) => void;
  addDish: (dishId: string, quantity?: number, replaceExisting?: boolean) => Promise<void>;
  confirmReplaceCart: () => Promise<void>;
  dismissConflict: () => void;
  changeQuantity: (dishId: string, quantity: number) => Promise<void>;
  removeDish: (dishId: string) => Promise<void>;
  clearCart: () => Promise<void>;
  startPreview: () => Promise<void>;
  authorizeHighValue: () => Promise<void>;
  submitOrder: () => Promise<OrderRecord | null>;
  clearError: () => void;
  invalidateCheckoutUi: (notice?: string) => void;
}

const CartContext = createContext<CartContextValue | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const { token } = useAuth();
  const [cart, setCart] = useState<CartView>(EMPTY_CART);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<CartReplaceConflict | null>(null);
  const [preview, setPreview] = useState<PreviewOrderResponse | null>(null);
  const [renewed, setRenewed] = useState<RenewConfirmationResponse | null>(null);
  const [confirmationNotice, setConfirmationNotice] = useState<string | null>(null);
  const [lastPlacedOrder, setLastPlacedOrder] = useState<OrderRecord | null>(null);

  const invalidateCheckoutUi = useCallback((notice?: string) => {
    setPreview(null);
    setRenewed(null);
    if (notice) {
      setConfirmationNotice(notice);
    }
  }, []);

  const refreshCart = useCallback(async () => {
    if (!token) {
      setCart(EMPTY_CART);
      setPreview(null);
      setRenewed(null);
      return;
    }
    setLoading(true);
    try {
      const next = await fetchCart(token);
      setCart(next);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(err.message);
      }
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void refreshCart();
  }, [refreshCart]);

  const applyCartSync = useCallback(
    (synced: CartView) => {
      setCart(synced);
      setPreview(null);
      setRenewed(null);
    },
    [],
  );

  const addDish = useCallback(
    async (dishId: string, quantity = 1, replaceExisting = false) => {
      if (!token) {
        return;
      }
      setError(null);
      try {
        const res = await addCartItem(token, dishId, quantity, replaceExisting);
        setCart(res);
        setConflict(null);
        if (res.previous_confirmations_invalidated) {
          invalidateCheckoutUi('Cart updated — previous preview confirmation was invalidated.');
        } else {
          invalidateCheckoutUi();
        }
      } catch (err) {
        if (err instanceof ApiClientError && err.code === 'CART_RESTAURANT_CONFLICT') {
          const details = err.details ?? {};
          setConflict({
            dishId,
            quantity,
            currentRestaurantId: (details.current_restaurant_id as string | null) ?? null,
            currentRestaurantName: (details.current_restaurant_name as string | null) ?? null,
            newRestaurantId: (details.new_restaurant_id as string | null) ?? null,
            newRestaurantName: (details.new_restaurant_name as string | null) ?? null,
            message: err.message,
          });
          return;
        }
        setError(err instanceof Error ? err.message : 'Unable to add item to cart.');
      }
    },
    [invalidateCheckoutUi, token],
  );

  const confirmReplaceCart = useCallback(async () => {
    if (!conflict) {
      return;
    }
    await addDish(conflict.dishId, conflict.quantity, true);
  }, [addDish, conflict]);

  const dismissConflict = useCallback(() => {
    setConflict(null);
  }, []);

  const changeQuantity = useCallback(
    async (dishId: string, quantity: number) => {
      if (!token) {
        return;
      }
      setError(null);
      try {
        const res = await updateCartItemQty(token, dishId, quantity);
        setCart(res);
        invalidateCheckoutUi(
          res.previous_confirmations_invalidated
            ? 'Cart modified — please re-run order preview before placing order.'
            : undefined,
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to update quantity.');
      }
    },
    [invalidateCheckoutUi, token],
  );

  const removeDish = useCallback(
    async (dishId: string) => {
      if (!token) {
        return;
      }
      setError(null);
      try {
        const res = await removeCartItem(token, dishId);
        setCart(res);
        invalidateCheckoutUi(
          res.previous_confirmations_invalidated
            ? 'Cart item removed — previous preview confirmation invalidated.'
            : undefined,
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to remove dish.');
      }
    },
    [invalidateCheckoutUi, token],
  );

  const clearCart = useCallback(async () => {
    if (!token) {
      return;
    }
    setError(null);
    try {
      const res = await clearCartApi(token);
      setCart(res);
      invalidateCheckoutUi();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to clear cart.');
    }
  }, [invalidateCheckoutUi, token]);

  const startPreview = useCallback(async () => {
    if (!token) {
      return;
    }
    setError(null);
    setConfirmationNotice(null);
    try {
      const p = await previewOrderApi(token);
      setPreview(p);
      setRenewed(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to preview order.');
    }
  }, [token]);

  const authorizeHighValue = useCallback(async () => {
    if (!token || !preview) {
      return;
    }
    setError(null);
    try {
      const r = await renewOrderConfirmationApi(token, preview.confirmation_token);
      setRenewed(r);
    } catch (err) {
      if (
        err instanceof ApiClientError &&
        (err.code === 'CONFIRMATION_EXPIRED' || err.code === 'CONFIRMATION_INVALIDATED')
      ) {
        invalidateCheckoutUi('Confirmation expired or invalidated. Please run Preview Order again.');
      }
      setError(err instanceof Error ? err.message : 'High-value authorization failed.');
    }
  }, [invalidateCheckoutUi, preview, token]);

  const submitOrder = useCallback(async (): Promise<OrderRecord | null> => {
    if (!token || !preview) {
      return null;
    }
    setError(null);
    try {
      const order = await placeOrderApi(
        token,
        preview.confirmation_token,
        renewed?.renewed_confirmation_token ?? null,
      );
      setLastPlacedOrder(order);
      setPreview(null);
      setRenewed(null);
      setConfirmationNotice(null);
      setCart(EMPTY_CART);
      return order;
    } catch (err) {
      if (
        err instanceof ApiClientError &&
        (err.code === 'CONFIRMATION_EXPIRED' || err.code === 'CONFIRMATION_INVALIDATED')
      ) {
        invalidateCheckoutUi('Preview expired or invalidated. Please preview your order again.');
      }
      setError(err instanceof Error ? err.message : 'Unable to place order.');
      return null;
    }
  }, [invalidateCheckoutUi, preview, renewed, token]);

  const clearError = useCallback(() => setError(null), []);

  const value = useMemo<CartContextValue>(
    () => ({
      cart,
      loading,
      error,
      conflict,
      preview,
      renewed,
      confirmationNotice,
      lastPlacedOrder,
      refreshCart,
      applyCartSync,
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
      invalidateCheckoutUi,
    }),
    [
      addDish,
      applyCartSync,
      authorizeHighValue,
      cart,
      changeQuantity,
      clearCart,
      clearError,
      confirmReplaceCart,
      confirmationNotice,
      conflict,
      dismissConflict,
      error,
      invalidateCheckoutUi,
      lastPlacedOrder,
      loading,
      preview,
      refreshCart,
      removeDish,
      renewed,
      startPreview,
      submitOrder,
    ],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useCart(): CartContextValue {
  const ctx = useContext(CartContext);
  if (!ctx) {
    throw new Error('useCart must be used inside CartProvider');
  }
  return ctx;
}
