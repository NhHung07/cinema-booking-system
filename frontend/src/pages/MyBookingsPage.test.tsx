import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getMyBookings } from "../api/bookingApi";
import { AuthProvider } from "../context/AuthContext";
import { MyBookingsPage } from "./MyBookingsPage";

vi.mock("../api/bookingApi", () => ({
  getMyBookings: vi.fn(),
  cancelBooking: vi.fn(),
}));

describe("MyBookingsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
  });

  it("loads enriched bookings in a single call, preserves cancelled seats, and disables cancel for past showtimes", async () => {
    const pastIso = new Date(Date.now() - 3600_000).toISOString();
    const futureIso = new Date(Date.now() + 3600_000).toISOString();

    vi.mocked(getMyBookings).mockResolvedValue([
      {
        id: 11,
        user_id: 2,
        showtime_id: 101,
        status: "CONFIRMED",
        created_at: new Date().toISOString(),
        seat_ids: [1],
        movie_id: 1,
        movie_title: "Phim Sắp Chiếu",
        poster_url: "/static/uploads/poster.png",
        room_name: "ROOM_1",
        start_time: futureIso,
        seat_labels: ["A1"],
        total_amount: 90000,
      },
      {
        id: 12,
        user_id: 2,
        showtime_id: 102,
        status: "CONFIRMED",
        created_at: new Date().toISOString(),
        seat_ids: [2],
        movie_id: 2,
        movie_title: "Phim Đã Chiếu",
        poster_url: null,
        room_name: "ROOM_2",
        start_time: pastIso,
        seat_labels: ["B2"],
        total_amount: 110000,
      },
      {
        id: 13,
        user_id: 2,
        showtime_id: 103,
        status: "CANCELLED",
        created_at: new Date().toISOString(),
        seat_ids: [],
        movie_id: 3,
        movie_title: "Phim Đã Hủy",
        poster_url: null,
        room_name: "ROOM_1",
        start_time: futureIso,
        seat_labels: ["A2", "B3"],
        total_amount: 200000,
      },
    ]);

    render(
      <MemoryRouter>
        <AuthProvider>
          <MyBookingsPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText("Phim Sắp Chiếu")).toBeInTheDocument();
    });

    expect(getMyBookings).toHaveBeenCalledTimes(1);
    expect(screen.getByText("A2, B3")).toBeInTheDocument();
    expect(screen.getByText("Đã quá giờ hủy vé")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Hủy đặt vé" })).toHaveLength(1);
  });
});
