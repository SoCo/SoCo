"""Compatibility module for `from_didl_string`.

`from_didl_string` now lives in `soco.data_structures`. It is re-exported here
so that existing imports from ``soco.data_structures_entry`` keep working.
"""

from .data_structures import from_didl_string  # noqa: F401

__all__ = ["from_didl_string"]
