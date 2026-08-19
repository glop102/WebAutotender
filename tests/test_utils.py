"""Tests for the helpers shared between the framework and the addons."""
import math

from pipeline_backend.utils import (
    INTEGER_EPSILON,
    human_readable_filesize,
    numeric_type_rounding_check,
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
