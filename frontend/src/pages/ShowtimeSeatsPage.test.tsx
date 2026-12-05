import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";

import { createSeatHold } from "../api/seatHoldApi";
import { ShowtimeSeatsPage } from "./ShowtimeSeatsPage";

vi.mock("../context/AuthContext", () => ({
  useAuth: () => ({ isAdmin: false, isAuthenticated: true, userEmail: "viewer@example.test" }),
}));

vi.mock("../api/showtimeApi", () => ({
  getShowtime: vi.fn().mockResolvedValue({
    id: 1,
    movie_id: 1,
    room_name: "ROOM_1",
    start_time: "2099-01-01T00:00:00Z",
  }),
  getShowtimeSeats: vi.fn().mockResolvedValue({
    showtime_id: 1,
    seat_hold_max_seats: 2,
    seats: [1, 2, 3].map((id) => ({
      seat_id: id,
      seat_number: `A${id}`,
      available: true,
      status: "AVAILABLE",
    })),
  }),
}));

vi.mock("../api/movieApi", () => ({ getMovieById: vi.fn().mockResolvedValue(null) }));

vi.mock("../api/seatHoldApi", () => ({
  createSeatHold: vi.fn(),
  getActiveSeatHold: vi.fn().mockResolvedValue(null),
}));

it("blocks extra seats at the server limit and submits only the replacement selection", async () => {
  window.sessionStorage.clear();
  vi.mocked(createSeatHold).mockResolvedValue({
    hold_id: "hold-1",
    showtime_id: 1,
    seat_ids: [2, 3],
    status: "ACTIVE",
    expires_at: "2099-01-01T00:00:00Z",
    booking_id: null,
  });
  render(
    <MemoryRouter initialEntries={["/showtimes/1/seats"]}>
      <Routes>
        <Route path="/showtimes/:showtimeId/seats" element={<ShowtimeSeatsPage />} />
      </Routes>
    </MemoryRouter>,
  );

  const a1 = await screen.findByRole("button", { name: /^Ghế A1 / });
  const a2 = screen.getByRole("button", { name: /^Ghế A2 / });
  const a3 = screen.getByRole("button", { name: /^Ghế A3 / });
  expect(screen.getByRole("status")).toHaveTextContent("tối đa 2 ghế");

  fireEvent.click(a1);
  fireEvent.click(a2);
  expect(a1).toBeEnabled();
  expect(a3).toBeDisabled();
  fireEvent.click(a3);
  expect(a3).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("status")).toHaveTextContent("Đã đạt giới hạn 2 ghế");
  expect(createSeatHold).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Bỏ chọn ghế A1" }));
  expect(a3).toBeEnabled();
  fireEvent.click(a3);
  expect(a3).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
  await waitFor(() => {
    expect(createSeatHold).toHaveBeenCalledExactlyOnceWith({ showtime_id: 1, seat_ids: [2, 3] });
    expect(screen.getByRole("button", { name: "Xác nhận đặt vé" })).toBeEnabled();
  });
});
