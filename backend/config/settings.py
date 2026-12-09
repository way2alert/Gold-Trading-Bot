import os
import sys
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import BaseModel, Field


def sync_windows_user_env() -> None:
    """
    On Windows, ensures User Environment variables from HKCU\\Environment
    are loaded into os.environ if the current process inherited an older environment.
    Never exposes, prints, or logs variable values.
    """
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(key, i)
                        if name not in os.environ and val:
                            os.environ[name] = str(val)
                        i += 1
                    except OSError:
                        break
        except Exception:
            pass


# Pre-sync Windows User environment before Settings initialization
sync_windows_user_env()


def _is_pytest_process() -> bool:
    """True when executing inside an automated pytest run so local .env does not pollute test isolation."""
    return bool(os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules)


class Settings(BaseSettings):
    """
    Application-wide configuration loaded from environment variables and .env file.
    All safety parameters and data-integrity thresholds are declared here.
    """
    # Environment & Logging
    APP_ENV: str = Field(default="development", description="Runtime environment (development, test, paper)")
    LOG_LEVEL: str = Field(default="INFO", description="Log level (DEBUG, INFO, WARNING, ERROR)")
    
    # Market Data Configuration
    MARKET_DATA_PROVIDER: str = Field(
        default="twelvedata",
        description="Active market data feed provider (twelvedata, massive, replay, sifting)"
    )
    TWELVEDATA_API_KEY: str = Field(
        default="",
        description="TwelveData API Key. Leave empty for offline test modes"
    )
    TWELVEDATA_BASE_URL: str = Field(
        default="https://api.twelvedata.com",
        description="TwelveData REST API base URL"
    )
    TWELVEDATA_WS_URL: str = Field(
        default="wss://ws.twelvedata.com/v1/quotes/price",
        description="TwelveData WebSocket endpoint"
    )
    
    # Massive (formerly Polygon.io) Market Data Configuration
    MASSIVE_API_KEY: str = Field(
        default="",
        description="Massive (Polygon.io) API key for real-time WebSocket forex streaming"
    )
    MASSIVE_WS_URL: str = Field(
        default="wss://socket.massive.com/forex",
        description="Massive Forex WebSocket cluster URL"
    )
    MASSIVE_REST_URL: str = Field(
        default="https://api.massive.com",
        description="Massive REST API base URL"
    )

    # Sifting.io Market Data Configuration
    SIFTING_API_KEY: str = Field(
        default="",
        description="Sifting.io API key for real-time commodity WebSocket streaming"
    )
    SIFTING_WS_URL: str = Field(
        default="wss://stream.sifting.io/ws/v1",
        description="Sifting.io WebSocket endpoint"
    )
    SIFTING_REST_URL: str = Field(
        default="https://api.sifting.io",
        description="Sifting.io REST API base URL"
    )
    
    # Macro Economic Calendar
    FINNHUB_API_KEY: str = Field(
        default="",
        description="Finnhub API key for live macroeconomic calendar. Leave empty for mock/offline testing."
    )

    # Cloud AI - Google Gemini API
    GEMINI_API_KEY: str = Field(
        default="",
        description="Google Gemini API Key. Never logged or exposed to client."
    )
    GEMINI_MODEL: str = Field(
        default="gemini-2.5-flash",
        description="Target Gemini model for qualitative contextual audits"
    )
    GEMINI_TIMEOUT_SEC: float = Field(
        default=3.0,
        description="Strict maximum timeout in seconds for Gemini API response"
    )

    # Feed Integrity & Freshness Thresholds
    MAX_FEED_LATENCY_MS: int = Field(
        default=3000,
        description="Maximum allowed lag in milliseconds between provider timestamp and local UTC clock"
    )
    FEED_STALE_TIMEOUT_SEC: float = Field(
        default=10.0,
        description="Seconds of silence before feed transitions to STALE status"
    )
    MAX_ALLOWED_SPREAD_POINTS: float = Field(
        default=80.0,
        description="Maximum permissible indicative spread on XAUUSD before feed transitions to DEGRADED (80 pts = $0.80)"
    )

    # Broker Invariants
    ACTIVE_BROKER: str = Field(
        default="paper",
        description="Active broker execution engine. Strictly paper execution"
    )
    ENABLE_TRADEWILL_ADAPTER: bool = Field(
        default=False,
        description="Permanently disabled until official API documentation is verified"
    )
    INITIAL_PAPER_EQUITY: float = Field(
        default=10000.0,
        gt=0.0,
        description="Initial starting equity in USD for isolated paper simulation accounts"
    )

    # Dashboard Auth, MT5 Read-Only & Observation Governance
    DASHBOARD_API_KEY: str = Field(
        default="",
        description="API key protecting mutating dashboard control endpoints"
    )
    ALLOW_MT5_OFFICIAL_OBSERVATION: bool = Field(
        default=False,
        description="Explicit opt-in allowing exact MT5_READ_ONLY_TICK_FEED for 60-day counting"
    )
    MT5_SYMBOL: str = Field(default="XAUUSD", description="MT5 quote symbol")
    MT5_TERMINAL_PATH: str = Field(default="", description="Optional terminal64.exe path")
    MT5_SERVER_TIMEZONE: str = Field(default="Europe/Helsinki", description="MT5 broker server IANA timezone")
    NEWS_CALENDAR_PROVIDER: str = Field(
        default="finnhub",
        description="Macroeconomic news calendar provider: finnhub, forexfactory, or auto",
    )

    model_config = SettingsConfigDict(
        env_file=None if _is_pytest_process() else ".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()


def get_sifting_api_key() -> str:
    """
    Securely retrieves the SiftingIO API key directly via Python os.getenv('SIFTING_API_KEY').
    Fails safely with a clear exception message if missing or blank.
    Strictly guarantees the key value is NEVER printed, logged, or included in error messages.
    """
    sync_windows_user_env()
    key = os.getenv("SIFTING_API_KEY", "").strip()
    if not key:
        raise ValueError("SIFTING_API_KEY is not configured in environment variables.")
    return key


SUPPORTED_MARKET_DATA_PROVIDERS = ("twelvedata", "massive", "sifting", "replay", "mt5_readonly")
SUPPORTED_SERVER_PROVIDERS = ("none",) + SUPPORTED_MARKET_DATA_PROVIDERS

PROVIDER_CREDENTIAL_ENV_MAP = {
    "sifting": "SIFTING_API_KEY",
    "massive": "MASSIVE_API_KEY",
    "twelvedata": "TWELVEDATA_API_KEY",
}

PROVIDER_PROVENANCE_MAP = {
    "sifting": "SIFTINGIO_INDICATIVE_SPOT",
    "massive": "live_massive",
    "twelvedata": "TWELVEDATA_STREAM",
    "replay": "replay",
    "mt5_readonly": "MT5_READ_ONLY_TICK_FEED",
    "none": "none",
}


class ProviderResolution(BaseModel):
    """Structured result of unified provider and credential readiness resolution."""
    provider_name: str
    selection_source: str  # "CLI" | "ENV" | "SETTINGS"
    provenance_source: str
    is_live_provider: bool
    is_indicative_only: bool
    has_credentials: bool
    credential_status: str  # "CONFIGURED" | "NOT_CONFIGURED" | "NOT_REQUIRED" | "PROHIBITED_FOR_OBSERVATION"
    diagnostic: str


def get_provider_credential(provider_name: str) -> str:
    """
    Retrieves credential for the specified provider without exposing secret values.
    Prefers live process/User env over import-time Settings defaults while preserving
    test monkeypatching of `settings.<KEY>`.
    """
    norm = (provider_name or "").strip().lower()
    env_var = PROVIDER_CREDENTIAL_ENV_MAP.get(norm)
    if not env_var:
        return ""
    sync_windows_user_env()
    if env_var in os.environ:
        return (os.environ.get(env_var) or "").strip()
    return (getattr(settings, env_var, "") or "").strip()


def get_finnhub_api_key() -> str:
    """
    Retrieves FINNHUB_API_KEY without exposing secret values.
    Prefers live process/User env over import-time Settings defaults while preserving
    test monkeypatching of `settings.FINNHUB_API_KEY`.
    """
    sync_windows_user_env()
    if "FINNHUB_API_KEY" in os.environ:
        return (os.environ.get("FINNHUB_API_KEY") or "").strip()
    return (getattr(settings, "FINNHUB_API_KEY", "") or "").strip()


def get_news_calendar_provider() -> str:
    """Returns normalized NEWS_CALENDAR_PROVIDER ('finnhub', 'forexfactory', or 'auto')."""
    raw = os.environ.get("NEWS_CALENDAR_PROVIDER")
    if raw is not None and raw.strip():
        return raw.strip().lower()
    return (getattr(settings, "NEWS_CALENDAR_PROVIDER", "finnhub") or "finnhub").strip().lower()


def get_mt5_symbol() -> str:
    """Returns configured MetaTrader 5 quote symbol (defaults to XAUUSD)."""
    raw = os.environ.get("MT5_SYMBOL")
    if raw is not None and raw.strip():
        return raw.strip().upper()
    return (getattr(settings, "MT5_SYMBOL", "XAUUSD") or "XAUUSD").strip().upper()


def get_mt5_terminal_path() -> Optional[str]:
    """Returns optional terminal64.exe path for read-only MetaTrader 5 IPC."""
    raw = os.environ.get("MT5_TERMINAL_PATH")
    if raw is not None:
        return raw.strip() or None
    cfg = (getattr(settings, "MT5_TERMINAL_PATH", "") or "").strip()
    return cfg or None


def get_mt5_server_timezone() -> Optional[str]:
    """Returns IANA timezone for MT5 broker timestamps (defaults to Europe/Helsinki)."""
    if "MT5_SERVER_TIMEZONE" in os.environ:
        return (os.environ.get("MT5_SERVER_TIMEZONE") or "").strip() or None
    cfg = (getattr(settings, "MT5_SERVER_TIMEZONE", "Europe/Helsinki") or "").strip()
    return cfg or None


def resolve_market_data_provider(
    cli_provider: Optional[str] = None,
    allow_none: bool = False,
) -> ProviderResolution:
    """
    Single shared market-data provider resolver used across settings, daemon, launcher,
    and observation CLI.

    Precedence:
    1. Explicit CLI `--provider` value (never silently substituted)
    2. Live `MARKET_DATA_PROVIDER` environment variable (if set and non-blank)
    3. `settings.MARKET_DATA_PROVIDER` fallback
    """
    if cli_provider is not None:
        raw_provider = str(cli_provider).strip().lower()
        selection_source = "CLI"
    elif "MARKET_DATA_PROVIDER" in os.environ and os.environ["MARKET_DATA_PROVIDER"].strip():
        raw_provider = os.environ["MARKET_DATA_PROVIDER"].strip().lower()
        selection_source = "ENV"
    else:
        raw_provider = (settings.MARKET_DATA_PROVIDER or "").strip().lower()
        selection_source = "SETTINGS"

    allowed = SUPPORTED_SERVER_PROVIDERS if allow_none else SUPPORTED_MARKET_DATA_PROVIDERS
    if not raw_provider or raw_provider not in allowed:
        raise ValueError(
            f"Unsupported market data provider '{raw_provider}'. "
            f"Allowed providers: {', '.join(allowed)}."
        )

    provenance = PROVIDER_PROVENANCE_MAP[raw_provider]

    if raw_provider == "none":
        return ProviderResolution(
            provider_name="none",
            selection_source=selection_source,
            provenance_source="none",
            is_live_provider=False,
            is_indicative_only=False,
            has_credentials=False,
            credential_status="NOT_REQUIRED",
            diagnostic="No market data provider selected (standalone DISCONNECTED mode).",
        )

    if raw_provider == "replay":
        return ProviderResolution(
            provider_name="replay",
            selection_source=selection_source,
            provenance_source="replay",
            is_live_provider=False,
            is_indicative_only=False,
            has_credentials=False,
            credential_status="PROHIBITED_FOR_OBSERVATION",
            diagnostic="Replay mode selected; replay data is strictly prohibited for live observation.",
        )

    if raw_provider == "mt5_readonly":
        import importlib.util

        mt5_pkg_available = importlib.util.find_spec("MetaTrader5") is not None
        detail = (
            "MetaTrader5 Python IPC package is installed for read-only quote ingestion "
            "(MT5_READ_ONLY_TICK_FEED monitoring-only; requires running Windows MT5 terminal)."
            if mt5_pkg_available
            else "MetaTrader5 Python package is not installed in the active environment."
        )
        return ProviderResolution(
            provider_name="mt5_readonly",
            selection_source=selection_source,
            provenance_source=provenance,
            is_live_provider=mt5_pkg_available,
            is_indicative_only=True,
            has_credentials=mt5_pkg_available,
            credential_status="NOT_REQUIRED" if mt5_pkg_available else "NOT_CONFIGURED",
            diagnostic=detail,
        )

    env_key_name = PROVIDER_CREDENTIAL_ENV_MAP[raw_provider]
    key_present = bool(get_provider_credential(raw_provider))
    is_indicative = (raw_provider == "sifting")

    if raw_provider == "sifting":
        detail = (
            "Sifting.io API key is configured for commodity indicative spot reference streaming (SIFTINGIO_INDICATIVE_SPOT)."
            if key_present
            else "SIFTING_API_KEY is missing or unconfigured."
        )
    elif raw_provider == "massive":
        detail = (
            "Massive API key is configured for real-time WebSocket forex streaming."
            if key_present
            else "MASSIVE_API_KEY is missing or unconfigured."
        )
    else:
        detail = (
            "TwelveData API key is configured."
            if key_present
            else "TWELVEDATA_API_KEY is missing or unconfigured."
        )

    return ProviderResolution(
        provider_name=raw_provider,
        selection_source=selection_source,
        provenance_source=provenance,
        is_live_provider=key_present,
        is_indicative_only=is_indicative,
        has_credentials=key_present,
        credential_status="CONFIGURED" if key_present else "NOT_CONFIGURED",
        diagnostic=detail,
    )

