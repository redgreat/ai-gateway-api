import pytest

from app.gateway.executor import upstream_url


@pytest.mark.parametrize("path", ["/v1/models", "/v1/chat/completions", "/v1/embeddings"])
@pytest.mark.parametrize("suffix", ["", "/", "/v1", "/v1/"])
def test_upstream_url_adds_api_version_once(path: str, suffix: str) -> None:
    base = "https://provider.example/compatible-mode"
    assert upstream_url(base + suffix, path) == base + path
