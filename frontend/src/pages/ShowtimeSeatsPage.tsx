import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowLeft,
  Clock,
  Film,
  MapPin,
  Ticket,
  X,
  AlertCircle,
} from "lucide-react";

import {
  confirmSeatHold, createSeatHold, getActiveSeatHold, getSeatHold, releaseSeatHold, type SeatHold,
} from "../api/seatHoldApi";
import { getApiCode, getApiErrorMessage, getApiStatus } from "../api/errors";
import { getMovieById } from "../api/movieApi";
import { getShowtime, getShowtimeSeats } from "../api/showtimeApi";
import { BookingTicketModal } from "../components/BookingTicketModal";
import { ErrorMessage } from "../components/ErrorMessage";
import { Loading } from "../components/Loading";
import { SeatButton } from "../components/SeatButton";
import { useAuth } from "../context/AuthContext";
import type { Movie } from "../types/movie";
import type { Seat, SeatAvailability, Showtime } from "../types/showtime";
import { formatCurrency, formatDateTime } from "../utils/date";
import { getMovieMeta, getSeatPrice, isVipSeat } from "../utils/movieMeta";

const EMPTY_SEATS: Seat[] = [];
const DEFAULT_SEAT_HOLD_MAX_SEATS = 6;

function seatRow(seatNumber: string): string {
  return seatNumber.replace(/\d+$/, "") || "Khác";
}

export function ShowtimeSeatsPage() {
  const { isAdmin, isAuthenticated, userEmail } = useAuth();
  const { showtimeId: showtimeIdParam } = useParams();
  return <SeatCheckout key={`${showtimeIdParam}:${userEmail ?? ""}:${isAdmin}:${isAuthenticated}`}
                       showtimeId={Number(showtimeIdParam)} isAdmin={isAdmin}
                       account={isAuthenticated && !isAdmin ? userEmail : null} />;
}

function SeatCheckout({ showtimeId, isAdmin, account }: {
  showtimeId: number; isAdmin: boolean; account: string | null;
}) {
  const canBook = account !== null;
  const storageKey = `cinema:seat-hold:${account}:${showtimeId}`;
  const [hold, setHold] = useState<SeatHold | null>(null);
  const [clock, setClock] = useState(Date.now);
  const [needsStatusCheck, setNeedsStatusCheck] = useState(false);

  const [availability, setAvailability] = useState<SeatAvailability | null>(null);
  const seats = availability?.seats ?? EMPTY_SEATS;
  const seatHoldMaxSeats = availability?.seat_hold_max_seats ?? DEFAULT_SEAT_HOLD_MAX_SEATS;
  const [selectedSeatIds, setSelectedSeatIds] = useState<number[]>([]);
  const [showtime, setShowtime] = useState<Showtime | null>(null);
  const [movie, setMovie] = useState<Movie | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // State của modal thành công
  const [successModalOpen, setSuccessModalOpen] = useState(false);
  const [lastBookingId, setLastBookingId] = useState<number | null>(null);
  const [confirmedSeats, setConfirmedSeats] = useState<Seat[]>([]);

  async function loadData() {
    if (!Number.isInteger(showtimeId) || showtimeId <= 0) {
      setError("Showtime ID không hợp lệ.");
      setIsLoading(false);
      return;
    }
    setError(null);
    setIsLoading(true);
    try {
      // Khôi phục lượt đặt vé độc lập với việc tải thông tin hiển thị.
      void getShowtime(showtimeId)
        .then(async (foundShowtime) => {
          setShowtime(foundShowtime);
          setMovie(await getMovieById(foundShowtime.movie_id));
        })
        .catch(() => { /* Vẫn có thể hiển thị mã đơn khi không tải được thông tin phim. */ });
      const availability = await getShowtimeSeats(showtimeId);
      setAvailability(availability);
      setSelectedSeatIds([]);
      if (canBook) {
        const saved = readSavedHold();
        let recovered: SeatHold | null = null;
        if (saved) {
          try {
            recovered = await getSeatHold(saved);
          } catch (requestError) {
            if (getApiStatus(requestError) !== 404) throw requestError;
            saveHold(null);
          }
        }
        recovered ??= await getActiveSeatHold(showtimeId);
        if (recovered) applyHold(recovered, availability.seats);
      }
    } catch (requestError) {
      if (canBook) setNeedsStatusCheck(true);
      setError(getApiErrorMessage(requestError, "Không thể tải sơ đồ ghế của suất chiếu."));
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => {
    void loadData();
  }, []);

  useEffect(() => {
    if (hold?.status !== "ACTIVE" && !showtime) return;
    setClock(Date.now());
    const interval = window.setInterval(
      () => setClock(Date.now()),
      hold?.status === "ACTIVE" ? 1000 : 15000,
    );
    return () => window.clearInterval(interval);
  }, [hold, showtime]);

  const isShowtimeEnded = useMemo(() => {
    if (!showtime) return false;
    const startMs = Date.parse(showtime.start_time);
    return !Number.isNaN(startMs) && startMs <= clock;
  }, [showtime, clock]);
  const isSelectionLocked = !canBook || !!hold || isSubmitting || needsStatusCheck || isShowtimeEnded;
  const showSelectionHelp = canBook && !hold && !isShowtimeEnded;
  const selectionAtLimit = selectedSeatIds.length >= seatHoldMaxSeats;
  const canStartHold = !isSelectionLocked && selectedSeatIds.length > 0 && selectedSeatIds.length <= seatHoldMaxSeats;

  const remainingSeconds = hold?.status === "ACTIVE"
    ? Math.max(0, Math.ceil((Date.parse(hold.expires_at) - clock) / 1000))
    : 0;
  const selectedSeats = useMemo(
    () => seats.filter((seat) => selectedSeatIds.includes(seat.seat_id)),
    [seats, selectedSeatIds],
  );

  const seatsByRow = useMemo(() => {
    const grouped: Record<string, Seat[]> = {};
    for (const seat of seats) {
      const row = seatRow(seat.seat_number);
      grouped[row] = [...(grouped[row] ?? []), seat];
    }
    // Sắp xếp các ghế trong mỗi hàng theo số thứ tự ghế
    for (const row of Object.keys(grouped)) {
      grouped[row].sort((a, b) =>
        a.seat_number.localeCompare(b.seat_number, undefined, { numeric: true })
      );
    }
    return Object.entries(grouped).sort(([left], [right]) =>
      left.localeCompare(right, "vi")
    );
  }, [seats]);

  // Tính toán giá vé dựa theo cấu hình từ Backend API
  const { standardCount, standardTotal, vipCount, vipTotal, totalPrice } = useMemo(() => {
    let standard = 0;
    let standardSum = 0;
    let vip = 0;
    let vipSum = 0;
    for (const s of selectedSeats) {
      const seatIsVip = s.seat_type ? s.seat_type === "VIP" : isVipSeat(s.seat_number);
      const price = s.price ?? getSeatPrice(s.seat_number);
      if (seatIsVip) {
        vip++;
        vipSum += price;
      } else {
        standard++;
        standardSum += price;
      }
    }
    return {
      standardCount: standard,
      standardTotal: standardSum,
      vipCount: vip,
      vipTotal: vipSum,
      totalPrice: standardSum + vipSum,
    };
  }, [selectedSeats]);

  const bookedSeatsCount = useMemo(() => seats.filter((seat) => seat.status === "BOOKED").length, [seats]);
  const heldSeatsCount = useMemo(() => seats.filter((seat) => seat.status === "HELD").length, [seats]);
  const availableSeatsCount = useMemo(() => seats.filter((s) => s.available).length, [seats]);
  const occupancyPercentage = useMemo(() => {
    return seats.length > 0 ? Math.round((bookedSeatsCount / seats.length) * 100) : 0;
  }, [seats, bookedSeatsCount]);

  function readSavedHold() {
    try {
      return window.sessionStorage.getItem(storageKey);
    } catch {
      return null;
    }
  }

  function saveHold(id: string | null) {
    try {
      if (id === null) window.sessionStorage.removeItem(storageKey);
      else window.sessionStorage.setItem(storageKey, id);
    } catch {
      // Máy chủ vẫn khôi phục được lượt giữ còn hiệu lực khi bộ nhớ trình duyệt không khả dụng.
    }
  }

  function applyHold(current: SeatHold, currentSeats = seats) {
    setNeedsStatusCheck(false);
    if (current.status === "CONFIRMED" && current.booking_id !== null) {
      saveHold(current.hold_id);
      setConfirmedSeats(currentSeats.filter((seat) => current.seat_ids.includes(seat.seat_id)));
      setLastBookingId(current.booking_id);
      setSuccessModalOpen(true);
      setHold(null);
      setSelectedSeatIds([]);
    } else if (current.status === "ACTIVE") {
      saveHold(current.hold_id);
      setClock(Date.now());
      setHold(current);
      setSelectedSeatIds(current.seat_ids);
    } else {
      saveHold(null);
      setHold(null);
      setSelectedSeatIds([]);
      setError(current.status === "EXPIRED" ? "Lượt giữ ghế đã hết hạn. Vui lòng chọn lại." : "Lượt giữ ghế đã được hủy.");
    }
  }

  async function refreshSeats() {
    try {
      setAvailability(await getShowtimeSeats(showtimeId));
    } catch {
      // Giữ thông tin lượt giữ hoặc đơn đã xác nhận khi làm mới sơ đồ thất bại.
    }
  }

  function toggleSeat(seat: Seat) {
    if (isSelectionLocked || !seat.available) return;
    setSelectedSeatIds((current) => {
      if (current.includes(seat.seat_id)) return current.filter((seatId) => seatId !== seat.seat_id);
      if (current.length >= seatHoldMaxSeats) return current;
      return [...current, seat.seat_id];
    });
  }

  async function startHold() {
    if (!canStartHold) return;
    setError(null);
    setIsSubmitting(true);
    try {
      applyHold(await createSeatHold({ showtime_id: showtimeId, seat_ids: selectedSeatIds }));
      await refreshSeats();
    } catch (requestError) {
      const status = getApiStatus(requestError);
      const code = getApiCode(requestError);
      if (code === "seats_unavailable") {
        await refreshSeats();
        setSelectedSeatIds([]);
        setError("Một hoặc nhiều ghế vừa được giữ hoặc đặt. Vui lòng chọn lại.");
      } else if (status === 503 || code === "booking_overloaded") {
        setError(getApiErrorMessage(requestError));
      } else if (status === undefined || status >= 500 || code === "active_hold_exists") {
        // Lỗi mạng hoặc máy chủ chưa cho biết chắc lượt giữ đã được tạo hay chưa.
        setNeedsStatusCheck(true);
        setError("Chưa xác nhận được lượt giữ ghế. Hãy kiểm tra trạng thái trước khi gửi lại.");
      } else {
        setError(getApiErrorMessage(requestError, "Không thể giữ ghế."));
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  async function checkHold() {
    if (!canBook || isSubmitting) return;
    setError(null);
    setIsSubmitting(true);
    try {
      const saved = hold?.hold_id ?? readSavedHold();
      const current = saved ? await getSeatHold(saved) : await getActiveSeatHold(showtimeId);
      if (current) applyHold(current);
      else {
        setNeedsStatusCheck(false);
        setSelectedSeatIds([]);
        setError("Chưa có lượt giữ ghế còn hiệu lực. Bạn có thể chọn và giữ ghế lại.");
      }
      await refreshSeats();
    } catch (requestError) {
      if (getApiStatus(requestError) === 404) {
        saveHold(null);
        setHold(null);
        setSelectedSeatIds([]);
        setNeedsStatusCheck(false);
        await refreshSeats();
      }
      setError(getApiErrorMessage(requestError, "Không thể kiểm tra lượt giữ ghế. Hãy thử lại khi có mạng."));
    } finally {
      setIsSubmitting(false);
    }
  }

  async function completeHold() {
    if (!hold || isSubmitting || needsStatusCheck) return;
    setError(null);
    setIsSubmitting(true);
    try {
      applyHold(await confirmSeatHold(hold.hold_id));
      await refreshSeats();
    } catch (requestError) {
      const status = getApiStatus(requestError);
      const code = getApiCode(requestError);
      if (
        status === 503 ||
        status === 429 ||
        code === "booking_overloaded" ||
        code === "rate_limit_exceeded"
      ) {
        setError(getApiErrorMessage(requestError));
      } else {
        setNeedsStatusCheck(true);
        setError("Chưa nhận được kết quả đặt vé. Hãy kiểm tra chính lượt giữ này trước khi đặt lại.");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  async function changeSeats() {
    if (!hold || isSubmitting || needsStatusCheck) return;
    setError(null);
    setIsSubmitting(true);
    try {
      await releaseSeatHold(hold.hold_id);
      applyHold({ ...hold, status: "RELEASED" });
      setError(null);
      await refreshSeats();
    } catch {
      setNeedsStatusCheck(true);
      setError("Chưa xác nhận được việc nhả ghế. Hãy kiểm tra trạng thái.");
    } finally {
      setIsSubmitting(false);
    }
  }

  if (isLoading) {
    return <Loading message="Đang tải sơ đồ phòng chiếu & ghế ngồi..." />;
  }
  if (error && seats.length === 0) {
    return <ErrorMessage message={error} onRetry={() => void loadData()} />;
  }

  const meta = movie ? getMovieMeta(movie) : null;

  return (
    <div className="seats-page-view">
      {/* Thanh điều hướng Breadcrumb */}
      <div className="back-bar">
        <Link
          className="back-link-v2"
          to={movie ? `/movies/${movie.id}` : "/movies"}
        >
          <ArrowLeft size={18} />
          <span>{movie ? `Quay lại: ${movie.title}` : "Quay lại"}</span>
        </Link>
      </div>

      {/* Banner tiêu đề thông tin suất chiếu */}
      {showtime && movie && meta && (
        <header className="seats-header-banner">
          <img
            src={meta.posterUrl}
            alt={movie.title}
            className="seats-header-banner__poster"
          />
          <div className="seats-header-banner__info">
            <div className="seats-header-banner__badges">
              <span className="badge badge--age">{meta.ageRating}</span>
              <span className="badge badge--format">{meta.format}</span>
            </div>
            <h1 className="seats-header-banner__title">{movie.title}</h1>
            <div className="seats-header-banner__details">
              <span className="header-detail-item">
                <MapPin size={15} />
                <span>Phòng {showtime.room_name}</span>
              </span>
              <span className="header-detail-item">
                <Clock size={15} />
                <span>{formatDateTime(showtime.start_time)}</span>
              </span>
              <span className="header-detail-item">
                <Film size={15} />
                <span>{movie.duration_minutes} phút</span>
              </span>
            </div>
          </div>
        </header>
      )}

      {error ? (
        <div className="alert alert--error">
          <AlertCircle size={20} />
          <div>{error}</div>
        </div>
      ) : null}

      {isShowtimeEnded && !isAdmin && !hold && !needsStatusCheck ? (
        <div className="alert alert--error">
          <AlertCircle size={20} />
          <div>
            Suất chiếu này đã bắt đầu hoặc kết thúc nên không thể đặt vé mới.{" "}
            <Link to={movie ? `/movies/${movie.id}` : "/movies"} style={{ textDecoration: "underline", color: "inherit", fontWeight: 700 }}>
              Chọn suất chiếu khác
            </Link>
          </div>
        </div>
      ) : null}

      {isAdmin ? (
        <div
          style={{
            margin: "1rem 0",
            padding: "1rem 1.25rem",
            borderRadius: "12px",
            background: "rgba(225, 29, 72, 0.08)",
            border: "1px solid rgba(225, 29, 72, 0.25)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "1rem",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
            <div
              style={{
                width: "36px",
                height: "36px",
                borderRadius: "8px",
                background: "rgba(225, 29, 72, 0.2)",
                color: "var(--color-primary)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <AlertCircle size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: "0.95rem" }}>
                Chế độ Quản trị viên: Giám sát sơ đồ phòng {showtime?.room_name}
              </div>
              <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                Tài khoản Admin dùng để quản lý hệ thống. Ghế màu tối là các vị trí đã có khách đặt.
              </div>
            </div>
          </div>

          <div style={{ display: "flex", gap: "1rem", alignItems: "center" }}>
            <div className="metric-chip">
              <span>Tổng: <strong>{seats.length}</strong> ghế</span>
            </div>
            <div className="metric-chip" style={{ color: "#f43f5e" }}>
              <span>Đã bán: <strong>{bookedSeatsCount}</strong></span>
            </div>
            <div className="metric-chip" style={{ color: "#10b981" }}>
              <span>Trống: <strong>{availableSeatsCount}</strong> · Đang giữ: <strong>{heldSeatsCount}</strong></span>
            </div>
            <div className="metric-chip">
              <span>Lấp đầy: <strong>{occupancyPercentage}%</strong></span>
            </div>
          </div>
        </div>
      ) : null}

      {/* Khu vực phòng chiếu */}
      <section className="cinema-hall">
        {/* Màn chiếu với hiệu ứng ánh sáng máy chiếu */}
        <div className="screen-container">
          <div className="screen-light-beam" />
          <div className="screen-curved">
            <span className="screen-label">MÀN HÌNH CHIẾU</span>
          </div>
        </div>

        {/* Chú thích loại ghế (Legend) */}
        <div className="seat-legend-v2" aria-label="Chú thích loại ghế">
          <div className="legend-item">
            <span className="legend-seat-sample legend-seat--standard" />
            <div className="legend-text">
              <span>Ghế Thường</span>
              <small>90.000 ₫</small>
            </div>
          </div>
          <div className="legend-item">
            <span className="legend-seat-sample legend-seat--vip" />
            <div className="legend-text">
              <span>Ghế VIP</span>
              <small>110.000 ₫</small>
            </div>
          </div>
          {!isAdmin ? (
            <div className="legend-item">
              <span className="legend-seat-sample legend-seat--selected" />
              <div className="legend-text">
                <span>Đang chọn</span>
                <small>Chưa xác nhận giữ</small>
              </div>
            </div>
          ) : null}
          <div className="legend-item">
            <span className="legend-seat-sample legend-seat--held" />
            <div className="legend-text"><span>Đang giữ</span><small>Không khả dụng</small></div>
          </div>
          <div className="legend-item">
            <span className="legend-seat-sample legend-seat--booked" />
            <div className="legend-text">
              <span>Đã bán</span>
              <small>Không khả dụng</small>
            </div>
          </div>
        </div>

        {/* Sơ đồ bố trí ghế */}
        {showSelectionHelp && (
          <p id="seat-selection-help" className="muted seat-selection-help" role="status">
            {selectionAtLimit
              ? `Đã đạt giới hạn ${seatHoldMaxSeats} ghế mỗi lượt. Bỏ chọn một ghế để chọn ghế khác.`
              : `Bạn có thể chọn tối đa ${seatHoldMaxSeats} ghế mỗi lượt.`}
          </p>
        )}
        <div
          className={`seat-grid-container${showSelectionHelp && selectionAtLimit ? " seat-grid-container--at-limit" : ""}`}
          role="group"
          aria-label="Sơ đồ ghế ngồi"
          aria-describedby={showSelectionHelp ? "seat-selection-help" : undefined}
        >
          <div className="seat-map-v2">
            {seatsByRow.map(([row, rowSeats]) => (
              <div className="seat-row-v2" key={row}>
                <span className="seat-row-v2__label">{row}</span>
                <div className="seat-row-v2__buttons">
                  {rowSeats.map((seat) => {
                    const selected = selectedSeatIds.includes(seat.seat_id);
                    return (
                      <SeatButton
                        key={seat.seat_id}
                        seat={seat}
                        selected={selected}
                        disabled={isSelectionLocked || (selectionAtLimit && !selected)}
                        onToggle={toggleSeat}
                      />
                    );
                  })}
                </div>
                <span className="seat-row-v2__label seat-row-v2__label--right">
                  {row}
                </span>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Dock tóm tắt đặt vé nổi ở cạnh dưới */}
      {isAdmin ? (
        <aside className="booking-summary-dock" style={{ borderColor: "rgba(225, 29, 72, 0.3)" }}>
          <div className="dock-content" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "1rem" }}>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontWeight: 600 }}>
                <span
                  style={{
                    fontSize: "0.7rem",
                    padding: "0.2rem 0.5rem",
                    borderRadius: "0.25rem",
                    background: "var(--color-primary)",
                    color: "#fff",
                    fontWeight: 700,
                  }}
                >
                  ADMIN MONITOR
                </span>
                <span>Phòng {showtime?.room_name} • Tỷ lệ đặt: {occupancyPercentage}% ({bookedSeatsCount}/{seats.length} ghế)</span>
              </div>
              <div style={{ fontSize: "0.85rem", color: "var(--text-muted)", marginTop: "0.25rem" }}>
                Thời gian chiếu: {formatDateTime(showtime?.start_time)}
              </div>
            </div>

            <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
              <Link
                to={movie ? `/movies/${movie.id}` : "/movies"}
                className="button button--secondary"
              >
                <span>Quay lại chi tiết phim</span>
              </Link>
              <Link
                to="/admin/movies/new"
                className="button button--glow"
              >
                <span>Quản trị phim</span>
              </Link>
            </div>
          </div>
        </aside>
      ) : (
        <aside className="booking-summary-dock">
          <div className="dock-content">
            <div className="dock-seats-info">
              <span className="dock-label">{hold ? "Xem lại đơn đặt vé" : "Ghế đã chọn"} ({selectedSeats.length})</span>
              {hold && <span>Suất {formatDateTime(showtime?.start_time)} · Phòng {showtime?.room_name}</span>}
              {hold && <span>Thời gian giữ còn lại: {Math.floor(remainingSeconds / 60)}:{String(remainingSeconds % 60).padStart(2, "0")}</span>}
              {selectedSeats.length === 0 ? (
                <span className="dock-placeholder">Vui lòng chọn ghế trên sơ đồ</span>
              ) : (
                <div className="dock-seat-chips">
                  {selectedSeats.map((s) => (
                    <span
                      key={s.seat_id}
                      className={`dock-chip ${isVipSeat(s.seat_number) ? "dock-chip--vip" : ""}`}
                    >
                      <span>{s.seat_number}</span>
                      {!hold && <button
                        type="button"
                        className="dock-chip-remove"
                        disabled={isSubmitting || needsStatusCheck}
                        onClick={() => toggleSeat(s)}
                        aria-label={`Bỏ chọn ghế ${s.seat_number}`}
                      >
                        <X size={12} />
                      </button>}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="dock-pricing">
              <div className="dock-price-breakdown">
                {standardCount > 0 && (
                  <span>
                    {standardCount}x Thường ({formatCurrency(standardTotal)})
                  </span>
                )}
                {vipCount > 0 && (
                  <span>
                    {vipCount}x VIP ({formatCurrency(vipTotal)})
                  </span>
                )}
              </div>
              <div className="dock-total-price">
                <span className="total-label">Tổng cộng:</span>
                <strong className="total-number">{formatCurrency(totalPrice)}</strong>
              </div>
            </div>

            <div className="dock-action">
              {hold && !needsStatusCheck && remainingSeconds > 0 && (
                <button className="button button--secondary" type="button"
                        disabled={isSubmitting} onClick={() => void changeSeats()}>Đổi ghế</button>
              )}
              <button
                className="button button--large button--glow"
                type="button"
                onClick={() => {
                  if (needsStatusCheck || (hold && !remainingSeconds)) void checkHold();
                  else if (hold) void completeHold();
                  else void startHold();
                }}
                disabled={!canBook || isSubmitting || (!needsStatusCheck && !hold && !canStartHold)}
              >
                <Ticket size={18} />
                <span>{isSubmitting ? "Đang xử lý..." :
                  needsStatusCheck || (hold && !remainingSeconds) ? "Kiểm tra trạng thái" :
                  hold ? "Xác nhận đặt vé" :
                  isShowtimeEnded ? "Suất chiếu đã kết thúc" : "Tiếp tục"}</span>
              </button>
            </div>
          </div>
        </aside>
      )}

      {successModalOpen && (!movie || !showtime) && lastBookingId !== null && (
        <div className="alert" role="status">
          Đã xác nhận đơn #{lastBookingId}. <Link to="/my-bookings">Xem vé của tôi</Link>
        </div>
      )}
      <BookingTicketModal
        isOpen={successModalOpen}
        onClose={() => { saveHold(null); setSuccessModalOpen(false); }}
        movie={movie}
        showtime={showtime}
        selectedSeats={confirmedSeats}
        bookingId={lastBookingId}
      />
    </div>
  );
}
