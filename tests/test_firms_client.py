from datetime import date

import httpx
import pytest
import respx

from feux_pipeline.firms_client import (
    BASE_URL,
    FirmsClient,
    FirmsError,
    FirmsRateLimitError,
    FirmsRetryableError,
    RetryPolicy,
    build_url,
    check_body,
    redact,
)

from .conftest import VIIRS_HEADER, viirs_csv

URL = f"{BASE_URL}/KEY/VIIRS_SNPP_NRT/-5.5,41.2,9.8,51.2/2/2026-07-01"


def make_client(sleeps):
    return FirmsClient(
        "KEY", retry=RetryPolicy(max_attempts=3, base_delay_s=1), sleep=sleeps.append
    )


def test_build_url_and_bounds():
    assert build_url("KEY", "VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", 2, date(2026, 7, 1)) == URL
    with pytest.raises(ValueError):
        build_url("KEY", "VIIRS_SNPP_NRT", "x", 11, date(2026, 7, 1))


def test_redact_hides_key():
    assert "KEY" not in redact(URL, "KEY")


def test_check_body():
    assert check_body(VIIRS_HEADER + "\n").startswith("latitude")
    with pytest.raises(FirmsError):
        check_body("Invalid MAP_KEY.")
    with pytest.raises(FirmsRateLimitError):
        check_body("Exceeding allowed transaction limit.")
    with pytest.raises(FirmsRetryableError):
        check_body("<html>maintenance</html>")


@respx.mock
def test_fetch_success():
    body = viirs_csv(("43.1", "5.9", "2026-07-01", "1250"))
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))
    sleeps = []
    assert (
        make_client(sleeps).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
        == body
    )
    assert sleeps == []


@respx.mock
def test_retry_then_success_with_backoff():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectTimeout("timeout"),
            httpx.Response(200, text=VIIRS_HEADER + "\n"),
        ]
    )
    sleeps = []
    client = make_client(sleeps)
    client.fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert route.call_count == 3
    assert sleeps == [1, 2]  # backoff exponentiel
    assert client.requests_made == 3


@respx.mock
def test_gives_up_after_max_attempts():
    respx.get(URL).mock(return_value=httpx.Response(502))
    sleeps = []
    with pytest.raises(FirmsRetryableError):
        make_client(sleeps).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert len(sleeps) == 2


@respx.mock
def test_quota_depasse_en_http_400_est_reessaye():
    # Réponse réelle de FIRMS quand le quota est dépassé (2026-12-11) : un 400, pas un 429.
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(400, text="Exceeding allowed transaction limit."),
            httpx.Response(200, text=VIIRS_HEADER + "\n"),
        ]
    )
    sleeps = []
    make_client(sleeps).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert sleeps == [RetryPolicy().rate_limit_delay_s]


@respx.mock
def test_rate_limit_waits_longer():
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, text="Exceeding allowed transaction limit."),
            httpx.Response(200, text=VIIRS_HEADER + "\n"),
        ]
    )
    sleeps = []
    make_client(sleeps).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert sleeps == [RetryPolicy().rate_limit_delay_s]


@respx.mock
def test_invalid_key_is_not_retried():
    route = respx.get(URL).mock(return_value=httpx.Response(200, text="Invalid MAP_KEY."))
    with pytest.raises(FirmsError):
        make_client([]).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert route.call_count == 1


@respx.mock
def test_client_error_is_not_retried():
    route = respx.get(URL).mock(return_value=httpx.Response(400, text="bad"))
    with pytest.raises(FirmsError):
        make_client([]).fetch_csv("VIIRS_SNPP_NRT", "-5.5,41.2,9.8,51.2", date(2026, 7, 1), 2)
    assert route.call_count == 1
