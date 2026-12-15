import pytest

from app.auth import authorization_matches, validate_api_token_config


@pytest.mark.parametrize("token", [None, "", "change-me"])
def test_default_or_missing_token_is_rejected_outside_dev(token):
    with pytest.raises(RuntimeError, match="APP_API_TOKEN"):
        validate_api_token_config(token, "production")


def test_development_mode_allows_default_token():
    validate_api_token_config("change-me", "dev")


def test_bearer_authentication_requires_exact_token():
    assert authorization_matches("Bearer secret-token", "secret-token")
    assert not authorization_matches("Bearer wrong-token", "secret-token")
    assert not authorization_matches(None, "secret-token")
