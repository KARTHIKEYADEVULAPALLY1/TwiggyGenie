export type DietType = 'veg' | 'jain' | 'eggetarian' | 'nonveg';

export type OrderStatus =
  | 'PLACED'
  | 'ACCEPTED'
  | 'PREPARING'
  | 'OUT_FOR_DELIVERY'
  | 'DELIVERED'
  | 'CANCELLED';

export interface UserProfile {
  id: string;
  email: string | null;
  is_eval_user: boolean;
  diet: DietType;
  allergens: string[];
  city: string;
  budget: number | null;
  delivery_address: string | null;
  delivery_lat: number | null;
  delivery_lng: number | null;
  resolved_lat: number | null;
  resolved_lng: number | null;
  using_city_centroid_fallback: boolean;
  profile_hash: string;
}

export interface ProfilePatchResponse extends UserProfile {
  confirmations_invalidated: boolean;
}

export interface AuthResponse {
  token: string;
  user: UserProfile;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  description_untrusted: boolean;
  tagged_description: string;
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  eta_min_minutes: number | null;
  matching_dish_count: number | null;
}

export interface RestaurantListResponse {
  restaurants: RestaurantSummary[];
  total_matched: number;
}

export interface DishItem {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: 'veg' | 'egg' | 'nonveg' | string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  estimated_eta_minutes: number;
  is_safe_for_user: boolean;
  blocked_reasons: string[];
}

export interface RestaurantMenuResponse {
  restaurant: RestaurantSummary;
  dishes: DishItem[];
}

export interface CartLine {
  dish_id: string;
  name: string;
  unit_price: number;
  prep_minutes: number;
  quantity: number;
  line_total: number;
}

export interface CartView {
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartLine[];
  total_amount: number;
  max_prep_minutes: number | null;
  estimated_eta_minutes: number | null;
}

export interface CartMutationResponse extends CartView {
  previous_confirmations_invalidated: boolean;
}

export interface PreviewOrderResponse {
  confirmation_token: string;
  expires_at: string;
  restaurant_id: string;
  restaurant_name: string;
  delivery_address: string | null;
  items: CartLine[];
  total_amount: number;
  max_prep_minutes: number;
  eta_minutes: number;
  requires_additional_confirmation: boolean;
}

export interface RenewConfirmationResponse {
  renewed_confirmation_token: string;
  expires_at: string;
  total_amount: number;
  parent_confirmation_valid: boolean;
}

export interface OrderItemSnapshot {
  dish_id: string;
  dish_name: string;
  unit_price: number;
  prep_minutes: number;
  quantity: number;
}

export interface OrderRecord {
  order_id: string;
  restaurant_id: string;
  restaurant_name?: string | null;
  status: OrderStatus;
  total_amount: number;
  prep_minutes: number;
  eta_minutes: number;
  delivery_address: string | null;
  items: OrderItemSnapshot[];
  status_updated_at: string;
  created_at: string;
  is_simulated_tracking: boolean;
}

export interface OrderListResponse {
  orders: OrderRecord[];
}

export interface ToolTraceItem {
  tool_name: string;
  status: 'running' | 'succeeded' | 'failed';
  code?: string;
  summary: string;
}

export interface GenieMessageRecord {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  tool_traces: ToolTraceItem[];
  created_at: string;
}

export interface GenieSessionHistory {
  session_id: string;
  created_at: string;
  updated_at: string;
  messages: GenieMessageRecord[];
}

export interface GenieHistoryResponse {
  sessions: GenieSessionHistory[];
}

export interface OrderSseUpdate {
  order_id: string;
  status: OrderStatus;
  eta_minutes: number;
  updated_at?: string;
  simulated: boolean;
}

export interface OrderSseSnapshot {
  orders: OrderRecord[];
  simulated: boolean;
}
