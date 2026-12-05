import api from "./axios";
import type { Booking, CreateBookingPayload } from "../types/booking";

export function createIdempotencyKey(): string {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  const randomPart = Math.random().toString(36).slice(2, 12);
  return `bk-${Date.now().toString(36)}-${randomPart}`;
}

export async function createBooking(
  payload: CreateBookingPayload,
  idempotencyKey: string = createIdempotencyKey(),
): Promise<Booking> {
  const response = await api.post<Booking>("/bookings", payload, {
    headers: {
      "Idempotency-Key": idempotencyKey,
    },
  });
  return response.data;
}

export async function getMyBookings(): Promise<Booking[]> {
  const response = await api.get<Booking[]>("/bookings/me");
  return response.data;
}

export async function cancelBooking(bookingId: number): Promise<Booking> {
  const response = await api.delete<Booking>(`/bookings/${bookingId}`);
  return response.data;
}
