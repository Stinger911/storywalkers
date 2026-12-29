from urllib.parse import urlparse

from pydantic_core import PydanticCustomError


def is_valid_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def validate_optional_http_url(
    value: str | None,
    *,
    allow_bare_domain: bool = False,
    error_code: str = "invalid_url",
    error_message: str = "URL must use http or https with a valid hostname",
) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if is_valid_http_url(trimmed):
        return trimmed
    if allow_bare_domain and "://" not in trimmed and ":" not in trimmed.split("/")[0]:
        candidate = f"https://{trimmed}"
        if is_valid_http_url(candidate):
            return candidate
    raise PydanticCustomError(error_code, error_message)
