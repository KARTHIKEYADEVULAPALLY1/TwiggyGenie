import type {
  AuthResponse,
  CartMutationResponse,
  CartView,
  DietType,
  GenieHistoryResponse,
  OrderListResponse,
  OrderRecord,
  PreviewOrderResponse,
  ProfilePatchResponse,
  RenewConfirmationResponse,
  RestaurantListResponse,
  RestaurantMenuResponse,
  UserProfile,
} from '../types/api';

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface HealthResponse {
  status: string;
  database: 'ok' | 'not_configured' | 'unavailable';
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;

  constructor(status: number, code: string, message: string, details?: Record<string, unknown>) {
    super(message);
    this.name = 'ApiClientError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_URL?.trim();
  return configured ? configured.replace(/\/+$/, '') : 'http://localhost:8000';
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has('Content-Type') && options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let parsed: { error?: ApiErrorDetail; detail?: unknown; message?: string } | null = null;
    try {
      parsed = (await response.json()) as {
        error?: ApiErrorDetail;
        detail?: unknown;
        message?: string;
      };
    } catch {
      parsed = null;
    }
    const err = parsed?.error;
    let detailMessage: string | undefined;
    if (typeof parsed?.detail === 'string') {
      detailMessage = parsed.detail;
    } else if (Array.isArray(parsed?.detail) && parsed.detail.length > 0) {
      const first = parsed.detail[0] as { msg?: unknown };
      if (typeof first?.msg === 'string') {
        detailMessage = first.msg;
      }
    } else if (typeof parsed?.message === 'string') {
      detailMessage = parsed.message;
    }
    throw new ApiClientError(
      response.status,
      err?.code ?? 'HTTP_ERROR',
      err?.message ?? detailMessage ?? `Request failed with status ${response.status}`,
      err?.details,
    );
  }

  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiRequest<HealthResponse>('/health', { method: 'GET' });
}

export interface RegisterPayload {
  email: string;
  password: string;
  diet: DietType;
  allergens: string[];
  city: string;
  budget: number | null;
  delivery_address: string | null;
}

export function loginUser(email: string, password: string): Promise<AuthResponse> {
  return apiRequest<AuthResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
}

export function registerUser(payload: RegisterPayload): Promise<AuthResponse> {
  return apiRequest<AuthResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function fetchProfile(token: string): Promise<UserProfile> {
  return apiRequest<UserProfile>('/api/profile', { method: 'GET' }, token);
}

export interface ProfilePatchPayload {
  diet?: DietType;
  allergens?: string[];
  city?: string;
  budget?: number | null;
  delivery_address?: string | null;
  delivery_lat?: number | null;
  delivery_lng?: number | null;
}

export function updateProfile(
  token: string,
  payload: ProfilePatchPayload,
): Promise<ProfilePatchResponse> {
  return apiRequest<ProfilePatchResponse>(
    '/api/profile',
    { method: 'PATCH', body: JSON.stringify(payload) },
    token,
  );
}

export interface RestaurantFilterParams {
  city?: string;
  cuisine?: string;
  is_open?: boolean;
  min_rating?: number;
  price_band?: number;
  diet?: DietType;
  max_price?: number;
  max_spice?: number;
  max_eta_minutes?: number;
  q?: string;
  respect_profile?: boolean;
  limit?: number;
  offset?: number;
}

export function fetchRestaurants(
  token: string,
  filters: RestaurantFilterParams,
): Promise<RestaurantListResponse> {
  const params = new URLSearchParams();
  for (const [key, val] of Object.entries(filters)) {
    if (val !== undefined && val !== '' && val !== null) {
      params.set(key, String(val));
    }
  }
  const qs = params.toString();
  return apiRequest<RestaurantListResponse>(
    `/api/restaurants${qs ? `?${qs}` : ''}`,
    { method: 'GET' },
    token,
  );
}

export function fetchRestaurantMenu(
  token: string,
  restaurantId: string,
  options: { safe_only?: boolean; max_price?: number; max_spice?: number } = {},
): Promise<RestaurantMenuResponse> {
  const params = new URLSearchParams();
  if (options.safe_only !== undefined) {
    params.set('safe_only', String(options.safe_only));
  }
  if (options.max_price !== undefined) {
    params.set('max_price', String(options.max_price));
  }
  if (options.max_spice !== undefined) {
    params.set('max_spice', String(options.max_spice));
  }
  const qs = params.toString();
  return apiRequest<RestaurantMenuResponse>(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu${qs ? `?${qs}` : ''}`,
    { method: 'GET' },
    token,
  );
}

export function fetchCart(token: string): Promise<CartView> {
  return apiRequest<CartView>('/api/cart', { method: 'GET' }, token);
}

export function addCartItem(
  token: string,
  dishId: string,
  quantity = 1,
  replaceExisting = false,
): Promise<CartMutationResponse> {
  return apiRequest<CartMutationResponse>(
    '/api/cart/items',
    {
      method: 'POST',
      body: JSON.stringify({
        dish_id: dishId,
        quantity,
        replace_existing: replaceExisting,
      }),
    },
    token,
  );
}

export function updateCartItemQty(
  token: string,
  dishId: string,
  quantity: number,
): Promise<CartMutationResponse> {
  return apiRequest<CartMutationResponse>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    { method: 'PATCH', body: JSON.stringify({ quantity }) },
    token,
  );
}

export function removeCartItem(token: string, dishId: string): Promise<CartMutationResponse> {
  return apiRequest<CartMutationResponse>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    { method: 'DELETE' },
    token,
  );
}

export function clearCartApi(token: string): Promise<CartMutationResponse> {
  return apiRequest<CartMutationResponse>('/api/cart', { method: 'DELETE' }, token);
}

export function previewOrderApi(token: string): Promise<PreviewOrderResponse> {
  return apiRequest<PreviewOrderResponse>('/api/orders/preview', { method: 'POST' }, token);
}

export function renewOrderConfirmationApi(
  token: string,
  confirmationToken: string,
): Promise<RenewConfirmationResponse> {
  return apiRequest<RenewConfirmationResponse>(
    '/api/orders/renew-confirmation',
    {
      method: 'POST',
      body: JSON.stringify({ confirmation_token: confirmationToken }),
    },
    token,
  );
}

export function placeOrderApi(
  token: string,
  confirmationToken: string,
  renewedConfirmationToken?: string | null,
): Promise<OrderRecord> {
  return apiRequest<OrderRecord>(
    '/api/orders',
    {
      method: 'POST',
      body: JSON.stringify({
        confirmation_token: confirmationToken,
        renewed_confirmation_token: renewedConfirmationToken ?? null,
      }),
    },
    token,
  );
}

export function fetchOrdersApi(token: string): Promise<OrderListResponse> {
  return apiRequest<OrderListResponse>('/api/orders', { method: 'GET' }, token);
}

export function cancelOrderApi(token: string, orderId: string): Promise<OrderRecord> {
  return apiRequest<OrderRecord>(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    { method: 'POST' },
    token,
  );
}

export function fetchGenieHistoryApi(token: string): Promise<GenieHistoryResponse> {
  return apiRequest<GenieHistoryResponse>('/api/genie/history', { method: 'GET' }, token);
}
