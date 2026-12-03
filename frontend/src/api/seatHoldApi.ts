import api from "./axios";
import type { CreateBookingPayload } from "../types/booking";

export interface SeatHold {
  hold_id: string;
  showtime_id: number;
  seat_ids: number[];
  status: "ACTIVE" | "EXPIRED" | "RELEASED" | "CONFIRMED";
  expires_at: string;
  booking_id: number | null;
}

export async function createSeatHold(payload: CreateBookingPayload): Promise<SeatHold> {
  return (await api.post<SeatHold>("/seat-holds", payload)).data;
}

export async function getActiveSeatHold(showtimeId: number): Promise<SeatHold | null> {
  return (await api.get<SeatHold | null>("/seat-holds/active", { params: { showtime_id: showtimeId } })).data;
}

export async function getSeatHold(id: string): Promise<SeatHold> {
  return (await api.get<SeatHold>(`/seat-holds/${encodeURIComponent(id)}`)).data;
}

export async function confirmSeatHold(id: string): Promise<SeatHold> {
  return (await api.post<SeatHold>(`/seat-holds/${encodeURIComponent(id)}/confirm`)).data;
}

export async function releaseSeatHold(id: string): Promise<void> {
  await api.delete(`/seat-holds/${encodeURIComponent(id)}`);
}
