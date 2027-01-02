"""The one error every policy gate raises, and the wrapper that turns it into a plain exit 1.

A gate used to be a Python `assert`, which `python -O` and PYTHONOPTIMIZE=1 delete, and whose failure
printed a traceback above the useful line. A gate now raises PolicyError; `run` prints its message and
exits 1. tests/test_policy.py refuses a new `assert` anywhere in scripts/.

Standard library only.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Callable


class PolicyError(Exception):
    """A policy gate refused: the message names what is wrong and how to fix it."""


def run(main: Callable[[list[str]], int], argv: list[str]) -> int:
    """`main(argv)`'s exit status; a PolicyError is printed as `error: <message>` and is status 1."""
    try:
        return main(argv)
    except PolicyError as refused:
        print(f"error: {refused}", file=sys.stderr)
        return 1
