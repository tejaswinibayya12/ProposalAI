import hmac


def validate_api_token_config(token: str | None, environment: str | None) -> None:
    if (not token or token.strip() in ("", "change-me")) and (environment or "").lower() != "dev":
        raise RuntimeError("Set APP_API_TOKEN to a non-default value before starting outside ENV=dev.")


def authorization_matches(authorization: str | None, expected_token: str) -> bool:
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer":
        supplied = ""
    return bool(expected_token) and hmac.compare_digest(supplied.strip(), expected_token)
