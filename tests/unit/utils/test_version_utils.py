"""Tests for version_utils."""

import pytest

from in_cluster_checks.utils.version_utils import SemVer, get_first_fixed_version, is_affected_version

AAP_NAMESPACE_SCOPED = [
    ("2.4.0-0", "2.4.0-0.1797516120"),
    ("2.5.0-0", "2.5.0-0.1797555191"),
    ("2.6.0-0", "2.6.0-0.1797526312"),
    ("2.7.0-0", "2.7.0-0.1797550173"),
]
ESO = [("1.0.0-0", "1.0.2"), ("1.1.0-0", "1.1.2"), ("1.2.0-0", "1.2.2"), ("1.3.0-0", "1.3.1")]


@pytest.mark.parametrize(
    "lower, higher",
    [
        ("1.0.0", "1.0.1"),
        ("1.9.0", "1.10.0"),
        ("7.14.1", "7.14.2-opr-1"),
        ("7.14.2-opr-1", "7.14.2-opr-2"),
        ("7.14.2-opr-2", "7.14.2-opr-10"),
        ("7.14.2-opr-2", "7.14.2"),
        ("2.5.0-0.1797553798", "2.5.0-0.1797553799"),
        ("2.5.0-0", "2.5.0-0.17"),
        ("0.157.9", "0.158.0-202612181007"),
        ("1.0.0-1", "1.0.0-alpha"),
    ],
)
def test_semver_ordering(lower, higher):
    assert SemVer(lower) < SemVer(higher)
    assert SemVer(higher) > SemVer(lower)


def test_semver_equality_ignores_v_prefix_build_metadata_and_short_core():
    assert SemVer("v2.33.3") == SemVer("2.33.3+build.5")
    assert SemVer("1.2") == SemVer("1.2.0")
    assert hash(SemVer("1.2")) == hash(SemVer("1.2.0"))
    assert str(SemVer(" v1.2.3 ")) == "v1.2.3"
    assert repr(SemVer("1.2.3")) == "SemVer('1.2.3')"
    assert SemVer("1.0.0") != "1.0.0"


@pytest.mark.parametrize("invalid", ["", "abc", "1..2", "1.2.3-", "latest"])
def test_semver_invalid(invalid):
    with pytest.raises(ValueError):
        SemVer(invalid)


@pytest.mark.parametrize(
    "version, ranges, expected",
    [
        ("1.17.3", [("0.0.0", "2.33.3")], True),
        ("2.33.3", [("0.0.0", "2.33.3")], False),
        ("2.4.0-0.17", AAP_NAMESPACE_SCOPED, True),
        ("2.5.0-0.1797553798", AAP_NAMESPACE_SCOPED, True),
        ("2.5.0-0.1797555190", AAP_NAMESPACE_SCOPED, True),
        ("2.5.0-0.1797555191", AAP_NAMESPACE_SCOPED, False),
        ("2.8.0-0.1", AAP_NAMESPACE_SCOPED, False),
        ("1.0.1", ESO, True),
        ("1.2.0-10", ESO, True),
        ("1.3.1", ESO, False),
        ("1.4.0", ESO, False),
        ("0.9.0", ESO, True),
        ("7.14.1", [("0.0.0", "7.14.2-opr-2")], True),
        ("7.14.2-opr-1", [("0.0.0", "7.14.2-opr-2")], True),
        ("7.14.2", [("0.0.0", "7.14.2-opr-2")], False),
        ("1.0.0", [], False),
    ],
)
def test_is_affected_version(version, ranges, expected):
    assert is_affected_version(version, ranges) is expected


def test_get_first_fixed_version_picks_stream():
    assert get_first_fixed_version("1.2.1", ESO) == "1.2.2"
    assert get_first_fixed_version("0.1.0", ESO) == "1.0.2"
    assert get_first_fixed_version("9.0.0", ESO) == "1.3.1"
    assert get_first_fixed_version("1.0.0", []) is None
