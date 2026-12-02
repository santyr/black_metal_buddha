from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_env: str
    public_base_url: str
    database_url: str
    phase1_api_enabled: bool
    square_environment: str
    square_api_version: str
    square_access_token: str | None
    square_location_id: str | None
    square_webhook_signature_key: str | None
    square_webhook_notification_url: str | None
    printful_token: str | None
    printful_store_id: str | None
    printful_mode: str
    printful_webhook_secret_key: str | None
    printful_webhook_public_key: str | None
    phase0_5_approved: bool
    email_mode: str
    smtp_host: str | None
    smtp_port: int
    smtp_username: str | None
    smtp_password: str | None
    email_from: str | None
    printful_confirm_enabled: bool = False
    app_secret_key: str | None = None
    admin_username: str | None = None
    admin_password: str | None = None
    admin_refunds_enabled: bool = False
    admin_cancel_fulfillment_enabled: bool = False
    owner_console_enabled: bool = False
    production_checkout_enabled: bool = False
    production_canary_approved: bool = False
    production_catalog_approved: bool = False
    production_catalog_fingerprint: str | None = None
    production_canary_mode: bool = False
    support_email: str | None = None
    printful_catalog_sync_enabled: bool = False
    printful_catalog_image_dir: str = str(Path(__file__).resolve().parents[1] / ".runtime" / "product-images")

    paypal_environment: str = "sandbox"
    paypal_client_id: str | None = None
    paypal_client_secret: str | None = None
    paypal_merchant_id: str | None = None
    paypal_webhook_id: str | None = None
    paypal_tax_rates: str | None = None
    paypal_guest_cards_verified: bool = False
    paypal_live_canary_order: str | None = None
    printful_simulate: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            paypal_environment=os.getenv("PAYPAL_ENVIRONMENT", "sandbox"),
            paypal_client_id=os.getenv("PAYPAL_CLIENT_ID", None),
            paypal_client_secret=os.getenv("PAYPAL_CLIENT_SECRET", None),
            paypal_merchant_id=os.getenv("PAYPAL_MERCHANT_ID", None),
            paypal_webhook_id=os.getenv("PAYPAL_WEBHOOK_ID", None),
            paypal_tax_rates=os.getenv("PAYPAL_TAX_RATES", None),
            printful_simulate=_bool("PRINTFUL_SIMULATE"),
            paypal_live_canary_order=os.getenv("PAYPAL_LIVE_CANARY_ORDER"),
            paypal_guest_cards_verified=_bool("PAYPAL_GUEST_CARDS_VERIFIED"),
            app_env=os.getenv("APP_ENV", "development"),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "https://blackmetalbuddha.com").rstrip("/"),
            database_url=os.getenv("DATABASE_URL", "sqlite:///./black_metal_buddha.db"),
            phase1_api_enabled=_bool("PHASE1_API_ENABLED", False),
            square_environment=os.getenv("SQUARE_ENVIRONMENT", "sandbox").lower(),
            square_api_version=os.getenv("SQUARE_API_VERSION", "2026-09-16"),
            square_access_token=os.getenv("SQUARE_ACCESS_TOKEN"),
            square_location_id=os.getenv("SQUARE_LOCATION_ID"),
            square_webhook_signature_key=os.getenv("SQUARE_WEBHOOK_SIGNATURE_KEY"),
            square_webhook_notification_url=os.getenv("SQUARE_WEBHOOK_NOTIFICATION_URL"),
            printful_token=os.getenv("PRINTFUL_TOKEN"),
            printful_store_id=os.getenv("PRINTFUL_STORE_ID"),
            printful_mode=os.getenv("PRINTFUL_MODE", "disabled").lower(),
            printful_webhook_secret_key=os.getenv("PRINTFUL_WEBHOOK_SECRET_KEY"),
            printful_webhook_public_key=os.getenv("PRINTFUL_WEBHOOK_PUBLIC_KEY"),
            phase0_5_approved=_bool("PHASE0_5_APPROVED", False),
            email_mode=os.getenv("EMAIL_MODE", "disabled").lower(),
            smtp_host=os.getenv("SMTP_HOST"),
            smtp_port=int(os.getenv("SMTP_PORT", "587")),
            smtp_username=os.getenv("SMTP_USERNAME"),
            smtp_password=os.getenv("SMTP_PASSWORD"),
            email_from=os.getenv("EMAIL_FROM"),
            printful_confirm_enabled=_bool("PRINTFUL_CONFIRM_ENABLED", False),
            app_secret_key=os.getenv("APP_SECRET_KEY"),
            admin_username=os.getenv("ADMIN_USERNAME"),
            admin_password=os.getenv("ADMIN_PASSWORD"),
            admin_refunds_enabled=_bool("ADMIN_REFUNDS_ENABLED", False),
            admin_cancel_fulfillment_enabled=_bool("ADMIN_CANCEL_FULFILLMENT_ENABLED", False),
            owner_console_enabled=_bool("OWNER_CONSOLE_ENABLED", False),
            production_checkout_enabled=_bool("PRODUCTION_CHECKOUT_ENABLED", False),
            production_canary_approved=_bool("PRODUCTION_CANARY_APPROVED", False),
            production_catalog_approved=_bool("PRODUCTION_CATALOG_APPROVED", False),
            production_catalog_fingerprint=os.getenv("PRODUCTION_CATALOG_FINGERPRINT"),
            production_canary_mode=_bool("PRODUCTION_CANARY_MODE", False),
            support_email=os.getenv("SUPPORT_EMAIL"),
            printful_catalog_sync_enabled=_bool("PRINTFUL_CATALOG_SYNC_ENABLED", False),
            printful_catalog_image_dir=os.getenv("PRINTFUL_CATALOG_IMAGE_DIR") or
                str(Path(__file__).resolve().parents[1] / ".runtime" / "product-images"),
        )

    @property
    def square_api_base(self) -> str:
        if self.square_environment == "production":
            return "https://connect.squareup.com"
        return "https://connect.squareupsandbox.com"

    @property
    def admin_enabled(self) -> bool:
        return bool(self.admin_username and self.admin_password and self.app_secret_key)

    @property
    def paypal_configured(self) -> bool:
        return bool(self.paypal_client_id and self.paypal_client_secret and self.paypal_merchant_id)

    def validate_safety(self) -> None:
        if self.paypal_environment not in {"sandbox", "production"}:
            raise ValueError("Invalid PAYPAL_ENVIRONMENT")
        if self.printful_simulate and (self.app_env == "production" or self.printful_mode != "disabled"
                                       or self.printful_confirm_enabled):
            raise ValueError("Printful simulation requires a nonproduction deployment with writes disabled")
        if self.paypal_configured:
            if (self.app_env == "production") != (self.paypal_environment == "production"):
                raise ValueError("PayPal credentials must match the deployment environment")
            if self.app_env != "production" and (self.printful_mode != "disabled" or self.printful_confirm_enabled):
                raise ValueError("PayPal staging forbids Printful writes")
        if self.printful_catalog_sync_enabled and (not self.printful_token or not self.printful_store_id):
            raise ValueError("Printful catalog sync requires a token and store ID")
        if self.printful_mode not in {"disabled", "draft", "production"}:
            raise ValueError("PRINTFUL_MODE must be disabled, draft, or production")
        if self.email_mode not in {"disabled", "console", "smtp"}:
            raise ValueError("EMAIL_MODE must be disabled, console, or smtp")
        if self.email_mode == "smtp" and (not self.smtp_host or not self.email_from):
            raise ValueError("SMTP_HOST and EMAIL_FROM are required when EMAIL_MODE=smtp")

        any_admin = bool(self.admin_username or self.admin_password or self.app_secret_key)
        if any_admin and not self.admin_enabled:
            raise ValueError(
                "ADMIN_USERNAME, ADMIN_PASSWORD, and APP_SECRET_KEY must be configured together"
            )

        if self.printful_mode == "production":
            if not self.phase0_5_approved:
                raise ValueError("Production Printful fulfillment requires PHASE0_5_APPROVED=true")
            if not self.printful_confirm_enabled:
                raise ValueError("Production Printful fulfillment requires PRINTFUL_CONFIRM_ENABLED=true")

        if self.app_env == "production" and self.phase1_api_enabled:
            missing: list[str] = []
            if not self.production_checkout_enabled:
                missing.append("PRODUCTION_CHECKOUT_ENABLED")
            if not self.phase0_5_approved:
                missing.append("PHASE0_5_APPROVED")
            if not self.production_canary_approved:
                missing.append("PRODUCTION_CANARY_APPROVED")
            if not self.production_catalog_approved:
                missing.append("PRODUCTION_CATALOG_APPROVED")
            if not self.production_catalog_fingerprint:
                missing.append("PRODUCTION_CATALOG_FINGERPRINT")
            missing.extend(self.paypal_live_requirements())
            if not self.paypal_guest_cards_verified:
                missing.append("PAYPAL_GUEST_CARDS_VERIFIED")
            if not self.paypal_live_canary_order:
                missing.append("PAYPAL_LIVE_CANARY_ORDER")
            if self.printful_mode != "production":
                missing.append("PRINTFUL_MODE=production")
            if not self.printful_confirm_enabled:
                missing.append("PRINTFUL_CONFIRM_ENABLED")
            if self.email_mode != "smtp":
                missing.append("EMAIL_MODE=smtp")
            if self.database_url.startswith("sqlite"):
                missing.append("PostgreSQL DATABASE_URL")
            if not self.admin_enabled:
                missing.append("admin credentials + APP_SECRET_KEY")
            if not self.support_email:
                missing.append("SUPPORT_EMAIL")
            if not self.printful_token:
                missing.append("PRINTFUL_TOKEN")
            if not self.printful_store_id:
                missing.append("PRINTFUL_STORE_ID")
            if not self.printful_webhook_secret_key:
                missing.append("PRINTFUL_WEBHOOK_SECRET_KEY")
            if missing:
                raise ValueError(
                    "Production checkout prerequisites are not satisfied: "
                    + ", ".join(missing)
                )


    def paypal_live_requirements(self) -> list[str]:
        checks = {
            "PAYPAL_ENVIRONMENT=production": self.paypal_environment == "production",
            "PAYPAL_CLIENT_ID": self.paypal_client_id,
            "PAYPAL_CLIENT_SECRET": self.paypal_client_secret,
            "PAYPAL_MERCHANT_ID": self.paypal_merchant_id,
            "PAYPAL_WEBHOOK_ID": self.paypal_webhook_id,
            "PAYPAL_TAX_RATES": self.paypal_tax_rates,
            "HTTPS PUBLIC_BASE_URL": self.public_base_url.startswith("https://"),
        }
        return [name for name, configured in checks.items() if not configured]

    def validate_canary_safety(self) -> None:
        missing: list[str] = []
        if self.app_env != "production":
            missing.append("APP_ENV=production")
        if self.phase1_api_enabled:
            missing.append("PHASE1_API_ENABLED=false")
        if self.production_checkout_enabled:
            missing.append("PRODUCTION_CHECKOUT_ENABLED=false")
        if not self.production_canary_mode:
            missing.append("PRODUCTION_CANARY_MODE=true")
        if not self.phase0_5_approved:
            missing.append("PHASE0_5_APPROVED=true")
        if not self.production_catalog_approved:
            missing.append("PRODUCTION_CATALOG_APPROVED=true")
        if not self.production_catalog_fingerprint:
            missing.append("PRODUCTION_CATALOG_FINGERPRINT")
        missing.extend(self.paypal_live_requirements())
        if self.printful_mode != "production":
            missing.append("PRINTFUL_MODE=production")
        if not self.printful_confirm_enabled:
            missing.append("PRINTFUL_CONFIRM_ENABLED=true")
        if self.email_mode != "smtp":
            missing.append("EMAIL_MODE=smtp")
        if self.database_url.startswith("sqlite"):
            missing.append("PostgreSQL DATABASE_URL")
        if not self.printful_token or not self.printful_store_id:
            missing.append("live Printful credentials")
        if not self.printful_webhook_secret_key:
            missing.append("PRINTFUL_WEBHOOK_SECRET_KEY")
        if not self.smtp_host or not self.email_from:
            missing.append("working SMTP configuration")
        if not self.admin_enabled:
            missing.append("admin credentials + APP_SECRET_KEY")
        if not self.support_email:
            missing.append("SUPPORT_EMAIL")
        if missing:
            raise ValueError("Production canary prerequisites are not satisfied: " + ", ".join(missing))


settings = Settings.from_env()
settings.validate_safety()
