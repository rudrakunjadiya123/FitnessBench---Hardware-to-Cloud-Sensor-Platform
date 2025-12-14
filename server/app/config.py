import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    allowed_pwa_origin: str | None
    auth_issuer: str | None
    auth_audience: str | None
    auth_jwks_url: str | None
    auth_algorithm: str = "RS256"

    @classmethod
    def from_environment(cls) -> "Settings":
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise RuntimeError("DATABASE_URL is required.")
        if not database_url.startswith("postgresql+psycopg://"):
            raise RuntimeError("DATABASE_URL must use PostgreSQL with psycopg.")

        environment = os.getenv("APP_ENV", "local")
        if environment not in {"local", "production"}:
            raise RuntimeError("APP_ENV must be 'local' or 'production'.")

        allowed_pwa_origin = os.getenv("ALLOWED_PWA_ORIGIN")
        if allowed_pwa_origin is None and environment == "local":
            allowed_pwa_origin = "http://localhost:5173"
        if allowed_pwa_origin == "*":
            raise RuntimeError("ALLOWED_PWA_ORIGIN must name one origin, not '*'.")

        auth_issuer = os.getenv("AUTH_ISSUER")
        auth_audience = os.getenv("AUTH_AUDIENCE")
        auth_jwks_url = os.getenv("AUTH_JWKS_URL")
        auth_algorithm = os.getenv("AUTH_JWT_ALGORITHM", "RS256")
        if auth_algorithm not in {"RS256", "ES256"}:
            raise RuntimeError("AUTH_JWT_ALGORITHM must be RS256 or ES256.")
        if environment == "production" and not all(
            [auth_issuer, auth_audience, auth_jwks_url]
        ):
            raise RuntimeError(
                "Production requires AUTH_ISSUER, AUTH_AUDIENCE, and AUTH_JWKS_URL."
            )
        if auth_jwks_url and not auth_jwks_url.startswith("https://"):
            raise RuntimeError("AUTH_JWKS_URL must use HTTPS.")
        if (
            environment == "production"
            and allowed_pwa_origin
            and not allowed_pwa_origin.startswith("https://")
        ):
            raise RuntimeError("Production ALLOWED_PWA_ORIGIN must use HTTPS.")

        return cls(
            database_url=database_url,
            allowed_pwa_origin=allowed_pwa_origin,
            auth_issuer=auth_issuer,
            auth_audience=auth_audience,
            auth_jwks_url=auth_jwks_url,
            auth_algorithm=auth_algorithm,
        )
