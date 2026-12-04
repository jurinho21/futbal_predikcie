"""Zdieľaná HTTP session s automatickým retry a predvolené hlavičky pre všetky scrapery."""

import requests
from requests.adapters import HTTPAdapter, Retry

_RETRY = Retry(
    total=3,
    backoff_factor=1.5,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {"User-Agent": USER_AGENT}


def headers(**extra: str) -> dict:
    """Predvolené hlavičky + vlastné, napr. headers(Referer="https://...", Accept="application/json")."""
    return {**DEFAULT_HEADERS, **extra}


def make_session() -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=_RETRY)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


# Singleton — všetky scrapery zdieľajú jednu session (connection pooling)
SESSION = make_session()
