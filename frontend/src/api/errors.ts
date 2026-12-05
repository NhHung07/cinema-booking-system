import axios from "axios";

import { parseRetryAfterMs } from "./retry";

interface FastApiErrorBody {
  detail?: unknown;
  code?: string;
}

const CODE_MESSAGES: Record<string, string> = {
  booking_overloaded: "Hệ thống đặt vé đang quá tải tạm thời. Vui lòng thử lại sau giây lát.",
  rate_limit_exceeded: "Bạn đã gửi quá nhiều yêu cầu. Vui lòng thử lại sau giây lát.",
  idempotency_key_conflict: "Mã giao dịch đã được sử dụng cho một đơn đặt vé khác.",
  invalid_idempotency_key: "Mã giao dịch đặt vé không hợp lệ.",
};

export function getApiErrorMessage(error: unknown, fallback = "Đã có lỗi xảy ra."): string {
  if (!axios.isAxiosError<FastApiErrorBody>(error)) {
    return fallback;
  }

  if (error.response?.status === 429) {
    const retryAfter = parseRetryAfterMs(error.response.headers);
    if (retryAfter !== null && retryAfter > 0) {
      return `Bạn đã gửi quá nhiều yêu cầu. Vui lòng thử lại sau ${Math.ceil(retryAfter / 1000)} giây.`;
    }
  }

  const code = error.response?.data?.code;
  if (code && CODE_MESSAGES[code]) {
    return CODE_MESSAGES[code];
  }

  const detail = error.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }

  if (!error.response) {
    return "Không thể kết nối đến backend. Hãy kiểm tra API có đang chạy không.";
  }

  const messages: Record<number, string> = {
    400: "Yêu cầu không hợp lệ.",
    401: "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
    404: "Không tìm thấy dữ liệu yêu cầu.",
    409: "Dữ liệu vừa thay đổi. Vui lòng tải lại và thử lại.",
    422: "Dữ liệu nhập vào chưa hợp lệ.",
    429: "Bạn đã gửi quá nhiều yêu cầu. Vui lòng thử lại sau giây lát.",
    500: "Server đang gặp lỗi. Vui lòng thử lại sau.",
    503: "Hệ thống đặt vé đang quá tải tạm thời. Vui lòng thử lại sau giây lát.",
  };
  return messages[error.response.status] ?? fallback;
}

export function getApiStatus(error: unknown): number | undefined {
  return axios.isAxiosError(error) ? error.response?.status : undefined;
}

export function getApiCode(error: unknown): string | undefined {
  return axios.isAxiosError<FastApiErrorBody>(error) ? error.response?.data?.code : undefined;
}
