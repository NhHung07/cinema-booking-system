import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  Ticket,
  Calendar,
  Clock,
  MapPin,
  QrCode,
  Film,
  AlertCircle,
  CheckCircle,
  XCircle,
  ArrowRight,
} from "lucide-react";

import { cancelBooking, getMyBookings } from "../api/bookingApi";
import { getApiErrorMessage } from "../api/errors";
import { ConfirmModal } from "../components/ConfirmModal";
import { Loading } from "../components/Loading";
import { useAuth } from "../context/AuthContext";
import type { Booking } from "../types/booking";
import { formatCurrency, formatDateTime } from "../utils/date";
import { getMovieMeta } from "../utils/movieMeta";

export function MyBookingsPage() {
  const { isAdmin } = useAuth();
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const [error, setError] = useState<string | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  // State của modal hủy vé
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  const [bookingToCancel, setBookingToCancel] = useState<number | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);

  // State của tab bộ lọc
  const [statusFilter, setStatusFilter] = useState<"ALL" | "CONFIRMED" | "CANCELLED">("ALL");

  async function loadData() {
    setError(null);
    setIsLoading(true);
    setNowMs(Date.now());
    try {
      const bookingsData = await getMyBookings();
      setBookings(bookingsData);
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Không thể tải danh sách vé của bạn."));
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => {
    void loadData();
  }, []);

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  // Danh sách booking đã lọc
  const filteredBookings = useMemo(() => {
    if (statusFilter === "ALL") return bookings;
    return bookings.filter((b) => b.status === statusFilter);
  }, [bookings, statusFilter]);

  function promptCancel(bookingId: number) {
    setBookingToCancel(bookingId);
    setCancelModalOpen(true);
  }

  async function handleConfirmCancel() {
    if (!bookingToCancel) return;
    setError(null);
    setSuccessNotice(null);
    setIsCancelling(true);
    try {
      await cancelBooking(bookingToCancel);
      setSuccessNotice(`Đã hủy vé #${bookingToCancel} thành công. Ghế đã được giải phóng.`);
      setCancelModalOpen(false);
      setBookingToCancel(null);
      await loadData();
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Không thể hủy vé."));
    } finally {
      setIsCancelling(false);
    }
  }

  if (isLoading) {
    return <Loading message="Đang tải danh sách vé của bạn..." />;
  }

  const confirmedCount = bookings.filter((b) => b.status === "CONFIRMED").length;
  const cancelledCount = bookings.filter((b) => b.status === "CANCELLED").length;

  return (
    <div className="my-bookings-view">
      <div className="page-heading">
        <div>
          <p className="eyebrow">Tài khoản & Đặt vé</p>
          <h1 className="section-title">
            <Ticket size={28} className="title-icon" />
            <span>Vé đã đặt của tôi</span>
          </h1>
        </div>
        <p className="muted">
          Quản lý toàn bộ vé điện tử, kiểm tra phòng chiếu và lịch sử giao dịch.
        </p>
      </div>

      {isAdmin ? (
        <div
          style={{
            margin: "1rem 0 1.5rem",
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
            <AlertCircle size={22} color="var(--color-primary)" />
            <div>
              <div style={{ fontWeight: 700, fontSize: "0.95rem" }}>
                Tài khoản Quản trị viên (Admin)
              </div>
              <div style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
                Tài khoản Admin dùng để quản trị phim và suất chiếu, không phát sinh giao dịch đặt vé cá nhân.
              </div>
            </div>
          </div>
          <Link to="/admin/movies/new" className="button button--small button--glow">
            Thêm phim & suất chiếu
          </Link>
        </div>
      ) : null}

      {error ? (
        <div className="alert alert--error">
          <AlertCircle size={20} />
          <div>{error}</div>
        </div>
      ) : null}

      {successNotice ? (
        <div className="alert alert--success">
          <CheckCircle size={20} />
          <div>{successNotice}</div>
        </div>
      ) : null}

      {/* Các tab lọc */}
      <div className="booking-filter-tabs">
        <button
          type="button"
          className={`filter-tab ${statusFilter === "ALL" ? "filter-tab--active" : ""}`}
          onClick={() => setStatusFilter("ALL")}
        >
          <span>Tất cả vé</span>
          <span className="tab-count">{bookings.length}</span>
        </button>
        <button
          type="button"
          className={`filter-tab ${statusFilter === "CONFIRMED" ? "filter-tab--active" : ""}`}
          onClick={() => setStatusFilter("CONFIRMED")}
        >
          <span className="dot dot--confirmed" />
          <span>Đang hiệu lực</span>
          <span className="tab-count">{confirmedCount}</span>
        </button>
        <button
          type="button"
          className={`filter-tab ${statusFilter === "CANCELLED" ? "filter-tab--active" : ""}`}
          onClick={() => setStatusFilter("CANCELLED")}
        >
          <span className="dot dot--cancelled" />
          <span>Đã hủy</span>
          <span className="tab-count">{cancelledCount}</span>
        </button>
      </div>

      {/* Danh sách booking */}
      {filteredBookings.length === 0 ? (
        <div className="empty-state">
          <Film size={48} className="empty-icon" />
          <h3 className="empty-state__title">
            {statusFilter === "ALL"
              ? "Bạn chưa có vé nào"
              : statusFilter === "CONFIRMED"
              ? "Bạn không có vé nào đang hiệu lực"
              : "Không có vé nào đã hủy"}
          </h3>
          <p className="muted">
            Khám phá danh sách phim đang chiếu tại CineVerse để chọn cho mình chỗ ngồi ưng ý nhất!
          </p>
          <Link to="/movies" className="button button--glow button--large">
            <Film size={18} />
            <span>Khám phá phim ngay</span>
            <ArrowRight size={16} />
          </Link>
        </div>
      ) : (
        <div className="booking-cards-list">
          {filteredBookings.map((booking) => {
            const meta = getMovieMeta({
              id: booking.movie_id ?? booking.showtime_id,
              title: booking.movie_title,
              poster_url: booking.poster_url,
            });
            const isConfirmed = booking.status === "CONFIRMED";
            const seatLabels = booking.seat_labels ?? [];
            const totalPrice = booking.total_amount ?? 0;
            const startMs = booking.start_time ? Date.parse(booking.start_time) : Number.NaN;
            const isShowtimeStarted = !Number.isNaN(startMs) && startMs <= nowMs;

            return (
              <article
                className={`ticket-pass-card ${!isConfirmed ? "ticket-pass-card--cancelled" : ""}`}
                key={booking.id}
              >
                {/* Phía bên trái / Thông tin vé chính */}
                <div className="ticket-pass-main">
                  <div className="ticket-pass-header">
                    <div className="ticket-pass-header__badges">
                      <span className="badge badge--booking-id">Mã vé: #{booking.id}</span>
                      <span className="badge badge--age">{meta.ageRating}</span>
                      <span className="badge badge--format">{meta.format}</span>
                    </div>

                    <div className="ticket-pass-status">
                      {isConfirmed ? (
                        <span className="status-pill status-pill--confirmed">
                          <CheckCircle size={14} />
                          <span>ĐÃ XÁC NHẬN</span>
                        </span>
                      ) : (
                        <span className="status-pill status-pill--cancelled">
                          <XCircle size={14} />
                          <span>ĐÃ HỦY VÉ</span>
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="ticket-pass-movie">
                    <img
                      src={meta.posterUrl}
                      alt={booking.movie_title ?? "Movie Poster"}
                      className="ticket-pass-poster"
                    />
                    <div className="ticket-pass-movie-details">
                      <h2 className="ticket-pass-title">
                        {booking.movie_id ? (
                          <Link to={`/movies/${booking.movie_id}`}>
                            {booking.movie_title ?? `Phim #${booking.movie_id}`}
                          </Link>
                        ) : (
                          booking.movie_title ?? `Showtime #${booking.showtime_id}`
                        )}
                      </h2>

                      <div className="ticket-pass-meta-grid">
                        <div className="meta-cell">
                          <span className="meta-cell__label">
                            <MapPin size={13} /> Phòng chiếu
                          </span>
                          <span className="meta-cell__value">
                            {booking.room_name ? `Phòng ${booking.room_name}` : "--"}
                          </span>
                        </div>

                        <div className="meta-cell">
                          <span className="meta-cell__label">
                            <Clock size={13} /> Suất chiếu
                          </span>
                          <span className="meta-cell__value">
                            {booking.start_time ? formatDateTime(booking.start_time) : "--"}
                          </span>
                        </div>

                        <div className="meta-cell">
                          <span className="meta-cell__label">
                            <Ticket size={13} /> Ghế ngồi ({seatLabels.length})
                          </span>
                          <span className="meta-cell__value meta-cell__seats">
                            {seatLabels.length > 0
                              ? seatLabels.join(", ")
                              : isConfirmed
                              ? "--"
                              : "Đã giải phóng khi hủy"}
                          </span>
                        </div>

                        <div className="meta-cell">
                          <span className="meta-cell__label">
                            <Calendar size={13} /> Ngày đặt vé
                          </span>
                          <span className="meta-cell__value">
                            {formatDateTime(booking.created_at)}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Đường răng cưa phân cách */}
                <div className="ticket-pass-divider">
                  <span className="cutout cutout--top" />
                  <div className="dashed-line" />
                  <span className="cutout cutout--bottom" />
                </div>

                {/* Phía bên phải / Cuống vé */}
                <div className="ticket-pass-stub">
                  <div className="stub-qr-wrapper">
                    <QrCode size={72} className="stub-qr" />
                    <span className="stub-serial">TICKET-{booking.id}</span>
                  </div>

                  <div className="stub-price-info">
                    <span className="stub-price-label">
                      {isConfirmed ? "Tổng thanh toán:" : "Giá trị đơn:"}
                    </span>
                    <strong className="stub-price-val">{formatCurrency(totalPrice)}</strong>
                  </div>

                  {isConfirmed ? (
                    isShowtimeStarted ? (
                      <span className="stub-cancelled-label">Đã quá giờ hủy vé</span>
                    ) : (
                      <button
                        className="button button--danger button--small button--wide"
                        type="button"
                        onClick={() => promptCancel(booking.id)}
                      >
                        Hủy đặt vé
                      </button>
                    )
                  ) : (
                    <span className="stub-cancelled-label">Vé không còn hiệu lực</span>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Modal xác nhận hủy vé */}
      <ConfirmModal
        isOpen={cancelModalOpen}
        onClose={() => setCancelModalOpen(false)}
        onConfirm={() => void handleConfirmCancel()}
        title="Xác nhận hủy vé đặt"
        message={`Bạn có chắc chắn muốn hủy vé #${bookingToCancel}? Ghế ngồi sẽ được giải phóng ngay lập tức cho các khách hàng khác.`}
        confirmText="Đồng ý hủy vé"
        cancelText="Giữ lại vé"
        isDanger={true}
        isLoading={isCancelling}
      />
    </div>
  );
}
