const SENSITIVE_KEY_SET = new Set([
  'password',
  'password_hash',
  'token',
  'access_token',
  'refresh_token',
  'bearer_token',
  'authorization',
  'api_key',
  'llm_api_key',
  'jwt_secret_key',
  'secret',
  'confirmation_token',
  'renewed_confirmation_token',
  'preview_token',
  'renewed_token',
]);

const JWT_PATTERN = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g;
const BEARER_PATTERN = /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi;
const API_KEY_PATTERN = /\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,})\b/g;
const KV_SECRET_PATTERN =
  /\b(password|api_key|confirmation_token|renewed_confirmation_token|access_token)\s*[:=]\s*['"]?([^\s,'"}]+)['"]?/gi;
const CATALOG_TAG_PATTERN = /<\/?untrusted_catalog_data(?:\s+[^>]*)?>/gi;

export function stripCatalogTags(input: string): string {
  if (!input) {
    return input;
  }
  return input
    .replace(CATALOG_TAG_PATTERN, '')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/ +\n/g, '\n')
    .trim();
}

function redactSecretsOnly(input: string): string {
  return input
    .replace(BEARER_PATTERN, 'Bearer [REDACTED]')
    .replace(JWT_PATTERN, '[REDACTED_JWT]')
    .replace(API_KEY_PATTERN, '[REDACTED_API_KEY]')
    .replace(KV_SECRET_PATTERN, '$1=[REDACTED]');
}

export function redactStreamingChunk(input: string): string {
  if (!input) {
    return input;
  }
  return redactSecretsOnly(input);
}

export function redactUiText(input: string): string {
  if (!input) {
    return input;
  }
  return redactSecretsOnly(stripCatalogTags(input));
}

export function redactUiObject<T>(value: T): T {
  if (typeof value === 'string') {
    return redactUiText(value) as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => redactUiObject(item)) as T;
  }
  if (value !== null && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (SENSITIVE_KEY_SET.has(k.toLowerCase())) {
        out[k] = v ? '[REDACTED]' : null;
      } else {
        out[k] = redactUiObject(v);
      }
    }
    return out as T;
  }
  return value;
}