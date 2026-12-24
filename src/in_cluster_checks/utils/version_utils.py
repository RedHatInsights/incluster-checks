"""
Version parsing and comparison utilities.

Implements semantic-versioning precedence (https://semver.org/#spec-item-11) for operator
ClusterServiceVersion versions such as "2.33.3", "7.14.2-opr-2" or "2.5.0-0.1797553799".
"""

import re
from functools import total_ordering

_VERSION_RE = re.compile(r"^v?(?P<core>\d+(?:\.\d+)*)(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_DIGIT_CHUNK_RE = re.compile(r"(\d+)")


def _prerelease_identifier_key(identifier: str) -> tuple:
    """Build a sort key for a single pre-release identifier.

    Numeric identifiers sort numerically and lower than alphanumeric ones (semver rule).
    Alphanumeric identifiers use natural ordering so that "opr-10" sorts after "opr-2".
    """
    if identifier.isdigit():
        return (0, int(identifier), ())
    chunks = tuple(
        (0, int(chunk), "") if chunk.isdigit() else (1, 0, chunk) for chunk in _DIGIT_CHUNK_RE.split(identifier)
    )
    return (1, 0, chunks)


@total_ordering
class SemVer:
    """Comparable semantic version.

    Examples:
        >>> SemVer("2.5.0-0.1797553798") < SemVer("2.5.0-0.1797553799")
        True
        >>> SemVer("7.14.2-opr-1") < SemVer("7.14.2-opr-2") < SemVer("7.14.2")
        True
    """

    def __init__(self, version: str):
        """Parse a version string.

        Args:
            version: Version string, optionally prefixed with "v".

        Raises:
            ValueError: If the string is not a valid version.
        """
        match = _VERSION_RE.match(version.strip())
        if not match:
            raise ValueError(f"Invalid version: {version!r}")
        self.raw = version.strip()
        core = [int(part) for part in match.group("core").split(".")]
        self.core = tuple(core + [0] * (3 - len(core)))
        pre = match.group("pre")
        self.prerelease = tuple(_prerelease_identifier_key(identifier) for identifier in pre.split(".")) if pre else ()

    def _key(self) -> tuple:
        # A release without a pre-release part has higher precedence than any of its pre-releases.
        return (self.core, not self.prerelease, self.prerelease)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._key() == other._key()

    def __lt__(self, other: "SemVer") -> bool:
        return self._key() < other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        return self.raw

    def __repr__(self) -> str:
        return f"SemVer({self.raw!r})"


def get_first_fixed_version(version: str, fixed_version_ranges: list[tuple[str, str]]) -> str | None:
    """Return the first fixed version of the release stream that ``version`` belongs to.

    Args:
        version: Installed version.
        fixed_version_ranges: List of ``(stream_floor, first_fixed_version)`` tuples. The stream of
            ``version`` is the one with the highest floor that is <= ``version``. A version newer than
            every stream belongs to the last stream.

    Returns:
        The first fixed version of the matching stream, or the lowest fixed version when ``version`` is
        older than every stream floor. None if ``fixed_version_ranges`` is empty.
    """
    if not fixed_version_ranges:
        return None
    installed = SemVer(version)
    ranges = sorted(fixed_version_ranges, key=lambda version_range: SemVer(version_range[0]))
    matching = [fixed for floor, fixed in ranges if SemVer(floor) <= installed]
    return matching[-1] if matching else ranges[0][1]


def is_affected_version(version: str, fixed_version_ranges: list[tuple[str, str]]) -> bool:
    """Check whether ``version`` is older than the fix of its release stream.

    Args:
        version: Installed version.
        fixed_version_ranges: List of ``(stream_floor, first_fixed_version)`` tuples.

    Returns:
        True if ``version`` is lower than the first fixed version of its stream.

    Raises:
        ValueError: If a version string cannot be parsed.
    """
    fixed = get_first_fixed_version(version, fixed_version_ranges)
    return fixed is not None and SemVer(version) < SemVer(fixed)
