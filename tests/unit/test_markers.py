"""neutralino._markers: environment markers of uv exports, evaluated for a
managed build's Linux target (spec 23 D4; fixtures from M0)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from neutralino._markers import evaluate_marker, linux_environment
from neutralino.errors import ValidationError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "uv_export"
X86_311 = linux_environment("3.11", "x86_64")
ARM_313 = linux_environment("3.13", "aarch64")


def _markers_in_fixtures() -> list[str]:
    found: set[str] = set()
    for path in FIXTURES.glob("*export*.txt"):
        for line in path.read_text("utf-8").splitlines():
            if ";" in line and not line.lstrip().startswith("#"):
                found.add(line.split(";", 1)[1].rstrip(" \\"))
    return sorted(found)


def test_every_marker_of_the_m0_exports_evaluates() -> None:
    markers = _markers_in_fixtures()
    assert len(markers) >= 10  # the fixtures are really read
    for m in markers:
        for env in (X86_311, ARM_313):
            assert isinstance(evaluate_marker(m, env), bool), m


@pytest.mark.parametrize(
    ("marker", "x86_311", "arm_313"),
    [
        ("sys_platform == 'win32'", False, False),
        ('sys_platform == "linux"', True, True),
        ("'linux' == sys_platform", True, True),
        ("sys_platform != 'emscripten' and sys_platform != 'win32'", True, True),
        (
            "(platform_machine == 'aarch64' or platform_machine == 'x86_64') and sys_platform == 'linux'",
            True,
            True,
        ),
        ("platform_machine == 'x86_64'", True, False),
        ("implementation_name != 'PyPy' and platform_python_implementation != 'PyPy'", True, True),
        (
            "implementation_name == 'cpython' and platform_python_implementation == 'CPython'",
            True,
            True,
        ),
        ("platform_system == 'Linux' and os_name == 'posix'", True, True),
        ("python_full_version < '3.12'", True, False),
        ("python_full_version >= '3.12'", False, True),
        ("python_full_version < '3.15' and sys_platform == 'linux'", True, True),
        ("python_version <= '3.11'", True, False),
        ("python_version > '3.11'", False, True),
        ("'3.12' > python_version", True, False),
        ("python_version == '3.11'", True, False),
        ("python_version != '3.13'", True, False),
        ("python_full_version >= '3.11.0'", True, True),
        ("sys_platform == 'linux' or sys_platform == 'win32' and python_version < '3'", True, True),
    ],
)
def test_marker_results(marker: str, x86_311: bool, arm_313: bool) -> None:
    assert evaluate_marker(marker, X86_311) is x86_311
    assert evaluate_marker(marker, ARM_313) is arm_313


@pytest.mark.parametrize(
    ("marker", "message"),
    [
        ("extra == 'dev'", "'extra' markers are not supported"),
        ("platform_release == '6.1'", "'platform_release' is not supported"),
        ("sys_platform in 'linux'", "operator 'in' is not supported"),
        ("python_version ~= '3.11'", "operator '~=' is not supported"),
        ("python_version === '3.11'", "operator '===' is not supported"),
        ("sys_platform < 'linux'", "only be compared with == or !="),
        ("python_full_version >= '3.11.4'", "depends on the patch version"),
        ("python_full_version < '3.11.4'", "depends on the patch version"),
        ("python_version < 'abc'", "not a plain version"),
        ("'a' == 'b'", "one variable and one quoted string"),
        ("sys_platform == 'linux' and", "ends too early"),
        ("(sys_platform == 'linux'", "missing ')'"),
        ("sys_platform == 'linux')", "unexpected ')'"),
        ("sys_platform = 'linux'", "cannot read the marker"),
        ("", "empty environment marker"),
    ],
)
def test_refused_markers_name_the_problem(marker: str, message: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(message)):
        evaluate_marker(marker, X86_311, "req.txt: 'x==1'")
