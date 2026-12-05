import { describe, expect, it, vi } from "vitest";

import api from "./axios";
import { createBooking, createIdempotencyKey } from "./bookingApi";

describe("bookingApi", () => {
  it("generates a valid ASCII Idempotency-Key", () => {
    const key = createIdempotencyKey();
    expect(key).toMatch(/^[A-Za-z0-9._:-]{1,128}$/);
  });

  it("sends an auto-generated Idempotency-Key header when creating a booking", async () => {
    const postSpy = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: 1,
        user_id: 2,
        showtime_id: 10,
        status: "CONFIRMED",
        created_at: "2026-12-05T02:00:00Z",
        seat_ids: [5],
      },
    });

    const result = await createBooking({ showtime_id: 10, seat_ids: [5] });

    expect(result.id).toBe(1);
    expect(postSpy).toHaveBeenCalledTimes(1);
    const [url, payload, config] = postSpy.mock.calls[0];
    expect(url).toBe("/bookings");
    expect(payload).toEqual({ showtime_id: 10, seat_ids: [5] });
    const headers = config?.headers as Record<string, string>;
    expect(headers["Idempotency-Key"]).toMatch(/^[A-Za-z0-9._:-]{1,128}$/);
  });

  it("reuses a supplied Idempotency-Key for safe retries", async () => {
    const postSpy = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: 1,
        user_id: 2,
        showtime_id: 10,
        status: "CONFIRMED",
        created_at: "2026-12-05T02:00:00Z",
        seat_ids: [5],
      },
    });

    await createBooking({ showtime_id: 10, seat_ids: [5] }, "retry-key-001");
    const [, , config] = postSpy.mock.calls[0];
    expect((config?.headers as Record<string, string>)["Idempotency-Key"]).toBe("retry-key-001");
  });
});
