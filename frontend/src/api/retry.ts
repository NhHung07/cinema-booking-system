import axios, { type AxiosError, type AxiosInstance, type InternalAxiosRequestConfig } from "axios";

export interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  __retryCount?: number;
  retry?: boolean;
}

export interface RetryOptions {
  maxRetries?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  sleep?: (ms: number) => Promise<void>;
  random?: () => number;
  now?: () => number;
}

const IDEMPOTENT_METHODS = new Set(["get", "head", "options", "put", "delete"]);
const RETRYABLE_STATUS_CODES = new Set([429, 502, 503, 504]);
const BOOKING_PATH = /^(?:\/api)?\/bookings\/?$/;
const CONFIRM_HOLD_PATH = /^(?:\/api)?\/seat-holds\/[^/]+\/confirm\/?$/;

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    globalThis.setTimeout(resolve, ms);
  });
}

function getHeaderCaseInsensitive(headers: unknown, name: string): unknown {
  if (!headers || typeof headers !== "object") {
    return undefined;
  }
  const maybeAxiosHeaders = headers as { get?: (key: string) => unknown };
  if (typeof maybeAxiosHeaders.get === "function") {
    const value = maybeAxiosHeaders.get(name);
    if (value !== undefined && value !== null && value !== "") {
      return value;
    }
  }
  const target = name.toLowerCase();
  for (const [key, value] of Object.entries(headers as Record<string, unknown>)) {
    if (key.toLowerCase() === target && value !== undefined && value !== null && value !== "") {
      return value;
    }
  }
  return undefined;
}

function stripQueryAndBase(url?: string): string {
  if (!url) {
    return "";
  }
  const withoutQuery = url.split("?")[0] ?? "";
  try {
    if (/^https?:\/\//i.test(withoutQuery)) {
      return new URL(withoutQuery).pathname;
    }
  } catch {
    // Nếu URL không hợp lệ, tiếp tục xử lý chuỗi đường dẫn ban đầu.
  }
  return withoutQuery;
}

export function isRetryableRequest(config?: RetryableRequestConfig): config is RetryableRequestConfig {
  if (!config || config.retry === false) {
    return false;
  }
  const method = (config.method ?? "get").toLowerCase();
  if (IDEMPOTENT_METHODS.has(method)) {
    return true;
  }
  if (method !== "post") {
    return false;
  }
  // Chỉ thử lại POST khi endpoint hỗ trợ xác nhận lại hoặc có khóa chống trùng.
  const path = stripQueryAndBase(config.url);
  return (
    CONFIRM_HOLD_PATH.test(path) ||
    (BOOKING_PATH.test(path) && getHeaderCaseInsensitive(config.headers, "idempotency-key") !== undefined)
  );
}

export function isRetryableError(error: unknown): boolean {
  if (axios.isCancel(error) || !axios.isAxiosError(error)) {
    return false;
  }
  if (error.code === "ERR_CANCELED") {
    return false;
  }
  if (!error.response) {
    return true;
  }
  return RETRYABLE_STATUS_CODES.has(error.response.status);
}

export function parseRetryAfterMs(headers: unknown, nowMs: number = Date.now()): number | null {
  const raw = getHeaderCaseInsensitive(headers, "retry-after");
  if (raw === undefined || raw === null) {
    return null;
  }
  const text = String(raw).trim();
  if (!text) {
    return null;
  }
  const seconds = Number(text);
  if (Number.isFinite(seconds) && seconds >= 0) {
    return Math.round(seconds * 1000);
  }
  const parsedDate = Date.parse(text);
  if (!Number.isNaN(parsedDate)) {
    return Math.max(0, parsedDate - nowMs);
  }
  return null;
}

export function computeRetryDelayMs(
  attemptIndex: number,
  error: AxiosError,
  options: Pick<RetryOptions, "baseDelayMs" | "maxDelayMs" | "random" | "now"> = {},
): number | null {
  const baseDelayMs = options.baseDelayMs ?? 250;
  const maxDelayMs = options.maxDelayMs ?? 5000;
  const random = options.random ?? Math.random;
  const now = options.now ?? Date.now;

  const retryAfterMs = parseRetryAfterMs(error.response?.headers, now());
  if (retryAfterMs !== null) {
    return retryAfterMs <= maxDelayMs ? retryAfterMs : null;
  }
  // Thêm độ trễ ngẫu nhiên để các client không đồng loạt gửi lại.
  const exponential = Math.min(maxDelayMs, baseDelayMs * 2 ** attemptIndex);
  return Math.round(exponential * (0.5 + 0.5 * random()));
}

export function attachRetryInterceptor(client: AxiosInstance, options: RetryOptions = {}): number {
  const maxRetries = options.maxRetries ?? 2;
  const sleep = options.sleep ?? defaultSleep;

  return client.interceptors.response.use(
    (response) => response,
    async (error: unknown) => {
      if (!isRetryableError(error)) {
        return Promise.reject(error);
      }
      const axiosError = error as AxiosError;
      const config = axiosError.config as RetryableRequestConfig | undefined;
      if (!config || !isRetryableRequest(config)) {
        return Promise.reject(error);
      }
      const attempt = config.__retryCount ?? 0;
      if (attempt >= maxRetries) {
        return Promise.reject(error);
      }
      const delayMs = computeRetryDelayMs(attempt, axiosError, options);
      if (delayMs === null) {
        return Promise.reject(error);
      }
      config.__retryCount = attempt + 1;
      if (delayMs > 0) {
        await sleep(delayMs);
      }
      return client.request(config);
    },
  );
}
