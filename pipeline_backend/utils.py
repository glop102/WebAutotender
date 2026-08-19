"""Helpers shared between the framework and the addons.

Nothing here is re-exported by `from pipeline_backend import *` - import it explicitly
as `from pipeline_backend.utils import ...` so what an addon depends on stays visible.
"""
import math

from .variables import Integer, Float

# How far off a whole number an arithmetic result may land and still count as one.
INTEGER_EPSILON = 1e-9

_FILESIZE_SUFFIXES = ["B", "KB", "MB", "GB", "TB", "ExB"]


def numeric_type_rounding_check(value: int | float) -> Integer | Float:
    """Wrap a raw arithmetic result in whichever numeric type actually fits it."""
    if isinstance(value, int):
        return Integer(value)
    if not math.isfinite(value):
        # inf and nan have no nearest integer to round to
        return Float(value)
    nearest = round(value)
    if math.isclose(value, nearest, rel_tol=INTEGER_EPSILON, abs_tol=INTEGER_EPSILON):
        return Integer(nearest)
    return Float(value)


def human_readable_filesize(size: int | float) -> str:
    """Format a byte count for a log line, e.g. 1500000 -> '1.50 MB'."""
    size = float(size)
    divcount = 0
    while size > 1000 and divcount < len(_FILESIZE_SUFFIXES) - 1:
        size /= 1000
        divcount += 1
    return f"{size:.2f} {_FILESIZE_SUFFIXES[divcount]}"
