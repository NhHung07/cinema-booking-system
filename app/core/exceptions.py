class ApplicationError(Exception):
    """Error cơ sở được dùng chung bởi domain và các application use case."""


class SeatHoldNotFoundError(ApplicationError):
    pass


class SeatHoldConflictError(ApplicationError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class UserAlreadyExistsError(ApplicationError):
    pass


class InvalidCredentialsError(ApplicationError):
    pass


class MovieNotFoundError(ApplicationError):
    pass


class ShowtimeNotFoundError(ApplicationError):
    pass


class SeatNotFoundError(ApplicationError):
    pass


class SeatDoesNotBelongToRoomError(ApplicationError):
    pass


class BookingNotFoundError(ApplicationError):
    pass


class SeatAlreadyBookedError(ApplicationError):
    pass


class UnauthorizedBookingAccessError(ApplicationError):
    pass


class InvalidBookingError(ApplicationError):
    pass


class InvalidTokenError(ApplicationError):
    pass


class InvalidIdempotencyKeyError(ApplicationError):
    pass


class IdempotencyKeyConflictError(ApplicationError):
    pass


class AdminAccessRequiredError(ApplicationError):
    pass


class AdminBookingForbiddenError(ApplicationError):
    pass
