from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from backend.app.core.config import Settings, get_settings
from backend.app.core.security import (
    create_session_token,
    hash_password,
    hash_session_token,
    secrets_match,
    verify_password,
)
from backend.app.db.session import SessionLocal
from backend.app.models import User, UserSession
from backend.app.services.audit_logging import record_event, request_context

router = APIRouter(prefix="/api/auth", tags=["auth"])
SESSION_COOKIE = "axelant_session"


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    invite_code: str = Field(min_length=1, max_length=256)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        username = value.strip()
        if len(username) < 3:
            raise ValueError("username must contain at least 3 non-space characters")
        return username


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return value.strip()


class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=8192)


class GoogleConfigResponse(BaseModel):
    client_id: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    role: str
    is_active: bool


def verify_google_credential(credential: str, client_id: str) -> dict[str, Any]:
    return google_id_token.verify_oauth2_token(
        credential,
        google_requests.Request(),
        client_id,
    )


async def issue_session(
    session: AsyncSession,
    user: User,
    response: Response,
    settings: Settings,
) -> User:
    token = create_session_token()
    now = datetime.now(UTC)
    user.last_login = now
    session.add(
        UserSession(
            token_hash=hash_session_token(token, settings.session_secret),
            user_id=user.id,
            expires_at=now + timedelta(hours=settings.session_lifetime_hours),
        )
    )
    await session.commit()
    await session.refresh(user)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_lifetime_hours * 60 * 60,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="strict",
        path="/",
    )
    return user


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest) -> User:
    settings = get_settings()
    if not secrets_match(payload.invite_code, settings.registration_invite_code):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid invite code")

    user = User(
        username=payload.username,
        password_hash=await run_in_threadpool(hash_password, payload.password),
    )
    async with SessionLocal() as session:
        session.add(user)
        try:
            await session.commit()
        except IntegrityError as error:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username already exists",
            ) from error
        await session.refresh(user)

    return user


@router.post("/login", response_model=UserResponse)
async def login(payload: LoginRequest, request: Request, response: Response) -> User:
    settings = get_settings()
    context = request_context(request)
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.username == payload.username))
        valid_password = user is not None and user.password_hash is not None and await run_in_threadpool(
            verify_password,
            user.password_hash,
            payload.password,
        )
        if not valid_password:
            # Recorded on its own session so the trail survives the 401 below.
            await record_event(
                event_type="login_failed",
                user_id=user.id if user is not None else None,
                event_metadata={
                    "username": payload.username,
                    "method": "password",
                    "reason": "invalid_credentials",
                    "success": False,
                    **context,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password",
            )
        if not user.is_active:
            await record_event(
                event_type="login_failed",
                user_id=user.id,
                event_metadata={
                    "username": user.username,
                    "method": "password",
                    "reason": "inactive_account",
                    "success": False,
                    **context,
                },
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive")

        authenticated = await issue_session(session, user, response, settings)
        await record_event(
            event_type="login_succeeded",
            user_id=authenticated.id,
            event_metadata={
                "username": authenticated.username,
                "method": "password",
                "success": True,
                **context,
            },
        )
        return authenticated


@router.get("/google/config", response_model=GoogleConfigResponse)
async def google_config() -> GoogleConfigResponse:
    return GoogleConfigResponse(client_id=get_settings().google_client_id)


@router.post("/google", response_model=UserResponse)
async def google_login(
    payload: GoogleLoginRequest,
    request: Request,
    response: Response,
) -> User:
    settings = get_settings()
    context = request_context(request)

    async def reject(reason: str, status_code: int, detail: str) -> HTTPException:
        # Only the reason code is stored: never the credential or any claim.
        await record_event(
            event_type="google_login_failed",
            event_metadata={
                "method": "google",
                "reason": reason,
                "success": False,
                **context,
            },
        )
        return HTTPException(status_code=status_code, detail=detail)

    if not settings.google_client_id:
        raise await reject(
            "not_configured",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Google login is not configured",
        )

    try:
        claims = await run_in_threadpool(
            verify_google_credential,
            payload.credential,
            settings.google_client_id,
        )
    except TransportError as error:
        raise await reject(
            "google_unavailable",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Google authentication is unavailable",
        ) from error
    except ValueError as error:
        raise await reject(
            "invalid_credential",
            status.HTTP_401_UNAUTHORIZED,
            "Invalid Google credential",
        ) from error

    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject or not isinstance(email, str) or not email:
        raise await reject(
            "invalid_credential",
            status.HTTP_401_UNAUTHORIZED,
            "Invalid Google credential",
        )
    if claims.get("email_verified") is not True:
        raise await reject(
            "email_not_verified",
            status.HTTP_401_UNAUTHORIZED,
            "Google email is not verified",
        )

    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.google_subject == subject))
        if user is None:
            username = email[:100]
            if await session.scalar(select(User.id).where(User.username == username)):
                suffix = f"#{subject[-8:]}"
                username = f"{email[: 100 - len(suffix)]}{suffix}"
            user = User(
                username=username,
                password_hash=None,
                google_subject=subject,
                is_active=True,
            )
            session.add(user)
            await session.flush()
        if not user.is_active:
            raise await reject(
                "inactive_account",
                status.HTTP_403_FORBIDDEN,
                "Account is inactive",
            )
        authenticated = await issue_session(session, user, response, settings)
        await record_event(
            event_type="google_login_succeeded",
            user_id=authenticated.id,
            event_metadata={
                "username": authenticated.username,
                "method": "google",
                "success": True,
                **context,
            },
        )
        return authenticated


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> None:
    settings = get_settings()
    if session_token:
        token_hash = hash_session_token(session_token, settings.session_secret)
        async with SessionLocal() as session:
            user_id = await session.scalar(
                select(UserSession.user_id).where(UserSession.token_hash == token_hash)
            )
            await session.execute(
                delete(UserSession).where(UserSession.token_hash == token_hash)
            )
            await session.commit()
        if user_id is not None:
            await record_event(
                event_type="logout",
                user_id=user_id,
                event_metadata={"success": True, **request_context(request)},
            )

    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="strict",
        path="/",
    )


async def get_current_user(
    session_token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> User:
    if not session_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    settings = get_settings()
    async with SessionLocal() as session:
        user = await session.scalar(
            select(User)
            .join(UserSession, UserSession.user_id == User.id)
            .where(
                UserSession.token_hash
                == hash_session_token(session_token, settings.session_secret),
                UserSession.expires_at > datetime.now(UTC),
                User.is_active.is_(True),
            )
        )

    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return user


@router.get("/me", response_model=UserResponse)
async def me(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    return current_user
