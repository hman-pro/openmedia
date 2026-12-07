"""Release version parsing and SemVer 2.0 precedence (research R3)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_VERSION = re.compile(
    r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?"
)


@total_ordering
@dataclass(frozen=True)
class Version:
    text: str
    core: tuple[int, int, int]
    prerelease: tuple[int | str, ...]

    @classmethod
    def parse(cls, text: object) -> Version | None:
        """Return the version, or None for anything that is not ``vX.Y.Z[-pre]``."""
        if not isinstance(text, str):
            return None
        match = _VERSION.fullmatch(text)
        if not match:
            return None
        pre = match.group(4)
        identifiers = tuple(int(x) if x.isdigit() else x for x in pre.split(".")) if pre else ()
        return cls(text, (int(match.group(1)), int(match.group(2)), int(match.group(3))), identifiers)

    def _key(self) -> tuple:
        # A version without prerelease ranks above its prereleases; numeric identifiers rank
        # below alphanumeric ones and compare numerically.
        pre = tuple((0, x, "") if isinstance(x, int) else (1, 0, x) for x in self.prerelease)
        return (self.core, 1 if not self.prerelease else 0, pre)

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        return self.text
