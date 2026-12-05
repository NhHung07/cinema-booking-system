import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SeatButton } from "./SeatButton";

describe("SeatButton", () => {
  it("calls onToggle when an available seat is clicked", () => {
    const onToggle = vi.fn();
    const seat = { seat_id: 1, seat_number: "A1", available: true, status: "AVAILABLE" as const };
    render(<SeatButton seat={seat} selected={false} onToggle={onToggle} />);

    const btn = screen.getByRole("button");
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(onToggle).toHaveBeenCalledWith(seat);
  });

  it("disables HELD and BOOKED seats with descriptive labels", () => {
    const onToggle = vi.fn();
    const { rerender } = render(
      <SeatButton
        seat={{ seat_id: 2, seat_number: "B3", available: false, status: "HELD" }}
        selected={false}
        onToggle={onToggle}
      />,
    );
    expect(screen.getByRole("button")).toBeDisabled();
    expect(screen.getByRole("button")).toHaveAttribute("aria-label", expect.stringContaining("Đang được giữ"));

    rerender(
      <SeatButton
        seat={{ seat_id: 3, seat_number: "C2", available: false, status: "BOOKED" }}
        selected={false}
        onToggle={onToggle}
      />,
    );
    expect(screen.getByRole("button")).toBeDisabled();
    expect(screen.getByRole("button")).toHaveAttribute("aria-label", expect.stringContaining("Đã được đặt"));
  });

  it("uses seat_type and price provided by backend API when present", () => {
    const onToggle = vi.fn();
    render(
      <SeatButton
        seat={{
          seat_id: 10,
          seat_number: "D1",
          available: true,
          status: "AVAILABLE",
          seat_type: "VIP",
          price: 125000,
        }}
        selected={false}
        onToggle={onToggle}
      />,
    );

    const btn = screen.getByRole("button");
    expect(btn.className).toContain("seat-btn--vip");
    expect(btn).toHaveAttribute("aria-label", expect.stringContaining("VIP"));
    expect(btn).toHaveAttribute("aria-label", expect.stringContaining("125.000"));
  });
});
