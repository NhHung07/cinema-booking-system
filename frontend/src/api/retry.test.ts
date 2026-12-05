import axios, { AxiosError, AxiosHeaders, type AxiosAdapter, type InternalAxiosRequestConfig } from "axios";
import { describe, expect, it, vi } from "vitest";

import {
  attachRetryInterceptor,
  computeRetryDelayMs,
  isRetryableError,
  isRetryableRequest,
  parseRetryAfterMs,
} from "./retry";

function makeConfig(overrides: Partial<InternalAxiosRequestConfig> = {}): InternalAxiosRequestConfig {
  return {
    headers: new AxiosHeaders(overrides.headers as Record<string, string> | undefined),
    method: "get",
    url: "/movies",
    ...overrides,
  };
}

function makeAxiosError(
  status?: number,
  headers: Record<string, string> = {},
  config: InternalAxiosRequestConfig = makeConfig(),
  code: string = "ERR_BAD_RESPONSE",
): AxiosError {
  const responseHeaders = new AxiosHeaders(headers);
  const response =
    status === undefined
      ? undefined
      : {
          status,
          statusText: "",
          headers: responseHeaders,
          config,
          data: {},
        };
  return new AxiosError("Request failed", code, config, undefined, response);
}

describe("retry policy", () => {
  it("retries idempotent methods and safe idempotent POST endpoints only", () => {
    expect(isRetryableRequest(makeConfig({ method: "get", url: "/movies" }))).toBe(true);
    expect(isRetryableRequest(makeConfig({ method: "delete", url: "/bookings/1" }))).toBe(true);
    expect(isRetryableRequest(makeConfig({ method: "put", url: "/movies/1" }))).toBe(true);

    expect(
      isRetryableRequest(
        makeConfig({
          method: "post",
          url: "/bookings",
          headers: new AxiosHeaders({ "Idempotency-Key": "bk-123" }),
        }),
      ),
    ).toBe(true);
    expect(isRetryableRequest(makeConfig({ method: "post", url: "/seat-holds/abc-1/confirm" }))).toBe(true);

    // Không tự động gửi lại POST không an toàn hoặc yêu cầu đã tắt retry.
    expect(isRetryableRequest(makeConfig({ method: "post", url: "/seat-holds" }))).toBe(false);
    expect(isRetryableRequest(makeConfig({ method: "post", url: "/bookings" }))).toBe(false);
    expect(
      isRetryableRequest(
        makeConfig({
          method: "post",
          url: "/movies",
          headers: new AxiosHeaders({ "Idempotency-Key": "unsupported" }),
        }),
      ),
    ).toBe(false);
    expect(isRetryableRequest(makeConfig({ method: "post", url: "/auth/login" }))).toBe(false);
    expect(isRetryableRequest(makeConfig({ method: "post", url: "/movies" }))).toBe(false);
    expect(isRetryableRequest({ ...makeConfig({ method: "get", url: "/movies" }), retry: false })).toBe(false);
  });

  it("classifies transient network and 429/502/503/504 errors as retryable", () => {
    expect(isRetryableError(makeAxiosError(undefined))).toBe(true);
    expect(isRetryableError(makeAxiosError(429))).toBe(true);
    expect(isRetryableError(makeAxiosError(502))).toBe(true);
    expect(isRetryableError(makeAxiosError(503))).toBe(true);
    expect(isRetryableError(makeAxiosError(504))).toBe(true);

    expect(isRetryableError(makeAxiosError(400))).toBe(false);
    expect(isRetryableError(makeAxiosError(401))).toBe(false);
    expect(isRetryableError(makeAxiosError(409))).toBe(false);
    expect(isRetryableError(makeAxiosError(422))).toBe(false);
    expect(isRetryableError(makeAxiosError(500))).toBe(false);
    expect(isRetryableError(makeAxiosError(undefined, {}, makeConfig(), "ERR_CANCELED"))).toBe(false);
  });

  it("parses Retry-After seconds/dates and applies capped exponential backoff with jitter", () => {
    expect(parseRetryAfterMs({ "Retry-After": "2" })).toBe(2000);
    expect(parseRetryAfterMs({ "retry-after": "Thu, 01 Jan 2099 00:00:05 GMT" }, Date.parse("Thu, 01 Jan 2099 00:00:02 GMT"))).toBe(3000);
    expect(parseRetryAfterMs({ "retry-after": "not-a-date" })).toBeNull();

    const errorWithHeader = makeAxiosError(503, { "Retry-After": "1" });
    expect(computeRetryDelayMs(0, errorWithHeader, { maxDelayMs: 5000 })).toBe(1000);

    const longWaitError = makeAxiosError(429, { "Retry-After": "60" });
    expect(computeRetryDelayMs(0, longWaitError, { maxDelayMs: 5000 })).toBeNull();

    const errorWithoutHeader = makeAxiosError(503);
    expect(
      computeRetryDelayMs(0, errorWithoutHeader, { baseDelayMs: 200, maxDelayMs: 5000, random: () => 0 }),
    ).toBe(100);
    expect(
      computeRetryDelayMs(1, errorWithoutHeader, { baseDelayMs: 200, maxDelayMs: 5000, random: () => 1 }),
    ).toBe(400);
  });

  it("returns the 429 response without replaying before Retry-After", async () => {
    const sleep = vi.fn().mockResolvedValue(undefined);
    const adapter: AxiosAdapter = vi.fn(async (config) => {
      throw makeAxiosError(429, { "Retry-After": "60" }, config);
    });
    const client = axios.create({ adapter });
    attachRetryInterceptor(client, { sleep });

    await expect(client.get("/movies")).rejects.toMatchObject({
      response: { status: 429, headers: { "Retry-After": "60" } },
    });
    expect(adapter).toHaveBeenCalledTimes(1);
    expect(sleep).not.toHaveBeenCalled();
  });

  it("retries transient failures with Retry-After and stops at maxRetries", async () => {
    const sleep = vi.fn().mockResolvedValue(undefined);
    let calls = 0;
    const adapter: AxiosAdapter = async (config) => {
      calls += 1;
      if (calls < 3) {
        throw makeAxiosError(503, { "Retry-After": "1" }, config);
      }
      return {
        data: [{ id: 1, title: "Interstellar" }],
        status: 200,
        statusText: "OK",
        headers: {},
        config,
      };
    };

    const client = axios.create({ adapter });
    attachRetryInterceptor(client, { maxRetries: 2, sleep });

    const response = await client.get("/movies");
    expect(response.status).toBe(200);
    expect(calls).toBe(3);
    expect(sleep).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenNthCalledWith(1, 1000);
    expect(sleep).toHaveBeenNthCalledWith(2, 1000);
  });

  it("preserves Idempotency-Key across keyed POST /bookings retries and skips unsafe POSTs", async () => {
    const sleep = vi.fn().mockResolvedValue(undefined);
    const seenKeys: string[] = [];
    let bookingAttempts = 0;

    const adapter: AxiosAdapter = async (config) => {
      if (config.url === "/bookings") {
        bookingAttempts += 1;
        const key = String((config.headers as AxiosHeaders).get("Idempotency-Key") ?? "");
        seenKeys.push(key);
        if (bookingAttempts === 1) {
          throw makeAxiosError(undefined, {}, config);
        }
        return { data: { id: 99 }, status: 201, statusText: "Created", headers: {}, config };
      }
      throw makeAxiosError(503, {}, config);
    };

    const client = axios.create({ adapter });
    attachRetryInterceptor(client, { maxRetries: 2, sleep, baseDelayMs: 100, random: () => 1 });

    const booked = await client.post(
      "/bookings",
      { showtime_id: 1, seat_ids: [2] },
      { headers: { "Idempotency-Key": "idem-abc" } },
    );
    expect(booked.data.id).toBe(99);
    expect(seenKeys).toEqual(["idem-abc", "idem-abc"]);
    expect(sleep).toHaveBeenCalledTimes(1);

    await expect(client.post("/auth/login", { email: "a@b.com", password: "pw" })).rejects.toBeDefined();
    await expect(client.post("/seat-holds", { showtime_id: 1, seat_ids: [2] })).rejects.toBeDefined();
    expect(sleep).toHaveBeenCalledTimes(1);
  });
});
