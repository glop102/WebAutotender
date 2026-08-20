"""Tests for the helpers shared between the framework and the addons."""
import asyncio
import email.message
import email.utils
import math
import time
import urllib.error
from datetime import datetime, timedelta, timezone

from pipeline_backend import utils
from pipeline_backend.utils import (
    DEFAULT_RETRY_AFTER,
    INTEGER_EPSILON,
    MAXIMUM_RETRY_AFTER,
    host_request_slot,
    human_readable_filesize,
    numeric_type_rounding_check,
    retry_after_seconds,
)
from pipeline_backend.variables import Integer, Float


class TestNumericTypeRoundingCheck:
    def test_int_stays_integer(self):
        result = numeric_type_rounding_check(7)
        assert type(result) == Integer
        assert result.value == 7

    def test_float_on_a_whole_number_becomes_integer(self):
        result = numeric_type_rounding_check(4.0)
        assert type(result) == Integer
        assert result.value == 4

    def test_float_off_a_whole_number_stays_float(self):
        result = numeric_type_rounding_check(4.25)
        assert type(result) == Float
        assert result.value == 4.25

    def test_accumulated_drift_counts_as_whole(self):
        assert 0.1 * 3 * 10 != 3.0
        result = numeric_type_rounding_check(0.1 * 3 * 10)
        assert type(result) == Integer
        assert result.value == 3

    def test_near_zero_drift_counts_as_zero(self):
        """The absolute tolerance carries this one - the relative test collapses at zero."""
        result = numeric_type_rounding_check(0.1 + 0.2 - 0.3)
        assert type(result) == Integer
        assert result.value == 0

    def test_just_outside_the_epsilon_stays_float(self):
        result = numeric_type_rounding_check(5.0 + INTEGER_EPSILON * 100)
        assert type(result) == Float

    def test_negative_values_round_to_the_nearest_integer(self):
        assert numeric_type_rounding_check(-3.0).value == -3
        assert type(numeric_type_rounding_check(-3.5)) == Float

    def test_infinity_stays_float(self):
        result = numeric_type_rounding_check(float("inf"))
        assert type(result) == Float
        assert math.isinf(result.value)

    def test_nan_stays_float(self):
        result = numeric_type_rounding_check(float("nan"))
        assert type(result) == Float
        assert math.isnan(result.value)

    def test_result_is_a_valid_workvariable(self):
        for raw in (7, 4.0, 4.25, -3.5, float("inf")):
            assert numeric_type_rounding_check(raw).is_valid()


class TestHumanReadableFilesize:
    def test_bytes_below_the_first_step(self):
        assert human_readable_filesize(0) == "0.00 B"
        assert human_readable_filesize(999) == "999.00 B"

    def test_steps_up_through_the_suffixes(self):
        assert human_readable_filesize(1500) == "1.50 KB"
        assert human_readable_filesize(1500000) == "1.50 MB"
        assert human_readable_filesize(1500000000) == "1.50 GB"
        assert human_readable_filesize(1500000000000) == "1.50 TB"

    def test_very_large_sizes_clamp_to_the_last_suffix(self):
        """The ssh addon's old copy ran divcount past the end of the table and IndexErrored."""
        assert human_readable_filesize(10**19).endswith(" ExB")
        assert human_readable_filesize(10**30).endswith(" ExB")

    def test_accepts_a_float_byte_count(self):
        assert human_readable_filesize(1500.0) == "1.50 KB"


class TestRetryAfterSeconds:
    def make_error(self, retry_after=None):
        headers = email.message.Message()
        if retry_after is not None:
            headers["Retry-After"] = retry_after
        return urllib.error.HTTPError("https://example.com/feed", 429, "Too Many Requests", headers, None)

    def test_a_plain_second_count_is_used_as_is(self):
        assert retry_after_seconds(self.make_error("120")) == 120

    def test_an_http_date_becomes_a_wait_in_seconds(self):
        retry_at = datetime.now(timezone.utc) + timedelta(seconds=90)
        assert 80 < retry_after_seconds(self.make_error(email.utils.format_datetime(retry_at))) <= 90

    def test_a_missing_header_falls_back_to_the_default(self):
        assert retry_after_seconds(self.make_error()) == DEFAULT_RETRY_AFTER

    def test_an_unparsable_header_falls_back_to_the_default(self):
        assert retry_after_seconds(self.make_error("soon please")) == DEFAULT_RETRY_AFTER

    def test_a_date_already_in_the_past_falls_back_to_the_default(self):
        retry_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        assert retry_after_seconds(self.make_error(email.utils.format_datetime(retry_at))) == DEFAULT_RETRY_AFTER

    def test_an_unreasonable_wait_is_capped(self):
        assert retry_after_seconds(self.make_error("999999")) == MAXIMUM_RETRY_AFTER


class TestHostRequestSlot:
    async def test_requests_to_one_host_are_spaced_out(self, monkeypatch):
        monkeypatch.setattr(utils, "HOST_REQUEST_INTERVAL", 0.05)
        url = "https://spacing.example/thing"

        started = time.monotonic()
        for _ in range(3):
            async with host_request_slot(url):
                pass

        # The first slot is free, the two after it each wait out the interval
        assert time.monotonic() - started >= 0.1

    async def test_a_different_host_does_not_wait(self, monkeypatch):
        monkeypatch.setattr(utils, "HOST_REQUEST_INTERVAL", 0.5)

        started = time.monotonic()
        async with host_request_slot("https://one.example/thing"):
            pass
        async with host_request_slot("https://two.example/thing"):
            pass

        assert time.monotonic() - started < 0.5

    async def test_only_one_request_to_a_host_is_in_flight_at_a_time(self, monkeypatch):
        monkeypatch.setattr(utils, "HOST_REQUEST_INTERVAL", 0.0)
        active = 0
        most_active = 0

        async def make_request():
            nonlocal active, most_active
            async with host_request_slot("https://concurrent.example/thing"):
                active += 1
                most_active = max(most_active, active)
                await asyncio.sleep(0.01)
                active -= 1

        await asyncio.gather(*[make_request() for _ in range(5)])
        assert most_active == 1
