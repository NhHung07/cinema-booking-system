import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getMe, login } from "../api/authApi";
import { AuthProvider } from "../context/AuthContext";
import { LoginPage } from "./LoginPage";

vi.mock("../api/authApi", () => ({
  login: vi.fn(),
  getMe: vi.fn(),
}));

describe("LoginPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
  });

  it("redirects admin consistently to /admin/dashboard after login", async () => {
    vi.mocked(login).mockResolvedValue({
      access_token: "token-admin",
      token_type: "bearer",
      role: "admin",
    });
    vi.mocked(getMe).mockResolvedValue({
      id: 1,
      email: "admin@cinema.com",
      full_name: "Admin Cinema",
      role: "admin",
      created_at: new Date().toISOString(),
    });

    render(
      <MemoryRouter initialEntries={["/login"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/admin/dashboard" element={<div>Admin Dashboard View</div>} />
            <Route path="/movies" element={<div>Movies View</div>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Admin \/ Người khởi tạo/i }));

    await waitFor(() => {
      expect(screen.getByText("Admin Dashboard View")).toBeInTheDocument();
    });
  });

  it("redirects customer consistently to /movies after login", async () => {
    vi.mocked(login).mockResolvedValue({
      access_token: "token-user",
      token_type: "bearer",
      role: "user",
    });
    vi.mocked(getMe).mockResolvedValue({
      id: 2,
      email: "demo@gmail.com",
      full_name: "Demo User",
      role: "user",
      created_at: new Date().toISOString(),
    });

    render(
      <MemoryRouter initialEntries={["/login"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/admin/dashboard" element={<div>Admin Dashboard View</div>} />
            <Route path="/movies" element={<div>Movies View</div>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Khách hàng \/ Đặt vé/i }));

    await waitFor(() => {
      expect(screen.getByText("Movies View")).toBeInTheDocument();
    });
  });

  it("ignores incompatible from state (admin logging in from /my-bookings goes to /admin/dashboard)", async () => {
    vi.mocked(login).mockResolvedValue({
      access_token: "token-admin",
      token_type: "bearer",
      role: "admin",
    });
    vi.mocked(getMe).mockResolvedValue({
      id: 1,
      email: "admin@cinema.com",
      full_name: "Admin Cinema",
      role: "admin",
      created_at: new Date().toISOString(),
    });

    render(
      <MemoryRouter initialEntries={[{ pathname: "/login", state: { from: "/my-bookings" } }]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/admin/dashboard" element={<div>Admin Dashboard View</div>} />
            <Route path="/my-bookings" element={<div>My Bookings View</div>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Admin \/ Người khởi tạo/i }));

    await waitFor(() => {
      expect(screen.getByText("Admin Dashboard View")).toBeInTheDocument();
    });
  });
});
