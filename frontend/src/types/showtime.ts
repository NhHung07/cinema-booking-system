export interface Showtime {
  id: number;
  movie_id: number;
  start_time: string;
  room_name: string;
  created_at: string | null;
}

export interface CreateShowtimePayload {
  movie_id: number;
  room_name: string;
  start_time: string;
}

export interface UpdateShowtimePayload {
  room_name: string;
  start_time: string;
}

export interface CinemaRoom {
  room_name: string;
  display_name: string;
  room_type: "STANDARD" | "VIP" | string;
  description: string;
  total_seats: number;
}

export interface Seat {
  seat_id: number;
  seat_number: string;
  available: boolean;
  status: "AVAILABLE" | "HELD" | "BOOKED";
  seat_type?: "STANDARD" | "VIP";
  price?: number;
}

export interface SeatAvailability {
  showtime_id: number;
  seat_hold_max_seats?: number;
  seats: Seat[];
}
