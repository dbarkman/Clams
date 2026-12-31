import logging

import httpx
import pytest

from clams import safebrowsing
from clams.settings import settings


@pytest.mark.parametrize("status, body, unsafe", [(200, {"matches": [{}]}, True), (200, {}, False), (403, {}, False)])
def test_the_key_goes_in_a_header_and_never_in_the_logs(monkeypatch, caplog, status, body, unsafe):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(status, json=body)

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(settings, "safe_browsing_key", "test-key")
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Client(transport=transport).post(url, **kw))
    caplog.set_level(logging.INFO)

    assert safebrowsing.is_unsafe("https://example.com/") is unsafe

    assert seen[0].headers["x-goog-api-key"] == "test-key"
    assert "safebrowsing.googleapis.com" in caplog.text
    assert "test-key" not in caplog.text
