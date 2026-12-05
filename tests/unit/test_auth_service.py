import pytest

from app.application.services.auth_service import AuthService
from app.core.config import Settings
from app.core.exceptions import InvalidCredentialsError, UserAlreadyExistsError
from app.core.security import decode_access_token
from app.domain.entities.user import User


class FakeUsers:
    def __init__(self) -> None:
        self.by_id: dict[int, User] = {}
        self.by_email: dict[str, User] = {}
        self.next_id = 1

    def get_by_id(self, user_id: int) -> User | None:
        return self.by_id.get(user_id)

    def get_by_email(self, email: str) -> User | None:
        return self.by_email.get(email)

    def add(self, user: User) -> User:
        created = User(
            id=self.next_id,
            email=user.email,
            password_hash=user.password_hash,
            full_name=user.full_name,
            role=user.role,
        )
        self.next_id += 1
        self.by_id[created.id] = created
        self.by_email[created.email] = created
        return created


class FakeAuthUnitOfWork:
    def __init__(self) -> None:
        self.users = FakeUsers()
        self.committed = False

    def __enter__(self) -> "FakeAuthUnitOfWork":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        del exc_type, exc_value, traceback

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        return None


@pytest.fixture
def auth_settings() -> Settings:
    return Settings(jwt_secret_key="unit-test-secret-key-at-least-thirty-two-bytes")


def test_register_normalizes_email_hashes_password_and_commits(auth_settings: Settings) -> None:
    uow = FakeAuthUnitOfWork()
    service = AuthService(uow, auth_settings)

    user = service.register("User@Example.COM", "supersecret123", "Test User")

    assert user.id == 1
    assert user.email == "user@example.com"
    assert user.password_hash != "supersecret123"
    assert user.role == "user"
    assert uow.committed is True


def test_register_rejects_duplicate_email(auth_settings: Settings) -> None:
    uow = FakeAuthUnitOfWork()
    service = AuthService(uow, auth_settings)
    service.register("dup@example.com", "supersecret123", "First User")

    with pytest.raises(UserAlreadyExistsError):
        service.register("DUP@example.com", "anothersecret123", "Second User")


def test_login_verifies_password_and_issues_valid_jwt(auth_settings: Settings) -> None:
    uow = FakeAuthUnitOfWork()
    service = AuthService(uow, auth_settings)
    registered = service.register("member@example.com", "supersecret123", "Member", role="admin")

    token, role = service.login("MEMBER@example.com", "supersecret123")

    assert role == "admin"
    assert decode_access_token(token, auth_settings) == registered.id


def test_login_rejects_unknown_email_or_wrong_password(auth_settings: Settings) -> None:
    uow = FakeAuthUnitOfWork()
    service = AuthService(uow, auth_settings)
    service.register("member@example.com", "supersecret123", "Member")

    with pytest.raises(InvalidCredentialsError):
        service.login("missing@example.com", "supersecret123")

    with pytest.raises(InvalidCredentialsError):
        service.login("member@example.com", "wrong-password")
