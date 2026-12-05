import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, it } from "vitest";

import { getApiCode, getApiErrorMessage, getApiStatus } from "./errors";

function makeAxiosError(status?: number, data?: unknown, responseHeaders?: Record<string, string>): AxiosError {
  const headers = new AxiosHeaders(responseHeaders);
  const response =
    status === undefined
      ? undefined
      : {
          status,
          statusText: "",
          headers,
          config: { headers },
          data,
        };
  return new AxiosError("Request failed", "ERR_BAD_RESPONSE", { headers }, undefined, response);
}

describe("errors", () => {
  it("translates 503 booking_overloaded to Vietnamese", () => {
    const err = makeAxiosError(503, {
      detail: "Booking capacity is full",
      code: "booking_overloaded",
    });

    expect(getApiStatus(err)).toBe(503);
    expect(getApiCode(err)).toBe("booking_overloaded");
    expect(getApiErrorMessage(err)).toContain("quá tải");
  });

  it("handles raw 503 without body and idempotency error codes", () => {
    expect(getApiErrorMessage(makeAxiosError(503, {}))).toContain("quá tải");
    expect(
      getApiErrorMessage(
        makeAxiosError(409, {
          detail: "Idempotency-Key was already used with a different booking",
          code: "idempotency_key_conflict",
        }),
      ),
    ).toContain("Mã giao dịch");
    expect(
      getApiErrorMessage(
        makeAxiosError(400, {
          detail: "Invalid key",
          code: "invalid_idempotency_key",
        }),
      ),
    ).toContain("không hợp lệ");
    expect(
      getApiErrorMessage(
        makeAxiosError(429, {
          detail: "Rate limited",
          code: "rate_limit_exceeded",
        }),
      ),
    ).toContain("quá nhiều yêu cầu");
    expect(getApiErrorMessage(makeAxiosError(429, {}))).toContain("quá nhiều yêu cầu");
  });

  it("returns network message when response is missing and fallback for unknown errors", () => {
    expect(getApiErrorMessage(makeAxiosError(undefined))).toContain("Không thể kết nối");
    expect(getApiErrorMessage(new Error("boom"), "Fallback msg")).toBe("Fallback msg");
  });

  it("shows the wait time from a rate-limited response", () => {
    const error = makeAxiosError(429, { code: "rate_limit_exceeded" }, { "Retry-After": "60" });
    expect(getApiErrorMessage(error)).toContain("60 giây");
  });
});
