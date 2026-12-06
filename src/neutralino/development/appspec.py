"""ApplicationSpec: the validated identity and choices of an application to
generate, shared by ``neutralino init``, the Designer, the Explorer export and
the MCP server (spec 03). Names are normalized once, here."""

from __future__ import annotations

import keyword
import re
import sys
import unicodedata
from dataclasses import dataclass, replace
from typing import Any

from .._appconfig import check_name, validate_app_id, validate_repository, validate_semver
from ..errors import ValidationError

__all__ = [
    "FEATURES",
    "PYTHON_PIN",
    "TEMPLATES",
    "ApplicationSpec",
    "distribution_name",
    "package_name",
]

# Templates (apptemplates.TEMPLATES describes them): "vanilla" is the HTML/JS
# frontend scaffold (not a Python package); the others are uv packages. The app
# templates (F06) are working applications with their own tests.
LEGACY_TEMPLATES = ("python-ui", "hybrid", "react", "designer", "vanilla")
APP_TEMPLATES = (
    "blank",
    "script-gui",
    "dashboard",
    "crud-sqlite",
    "file-processor",
    "sysadmin",
    "api-client",
    "monitoring",
    "document-editor",
    "settings-editor",
    "multi-window",
    "ai-chat",
    "terminal-console",
)
TEMPLATES = (*LEGACY_TEMPLATES, *APP_TEMPLATES)
PACKAGE_TEMPLATES = ("python-ui", "hybrid", "react", "designer", *APP_TEMPLATES)
DEFAULT_TEMPLATE = "python-ui"
# Optional parts of a package project (features.FEATURES implements them).
FEATURES = (
    "agents",
    "ci",
    "icons",
    "logging",
    "multi_window",
    "settings",
    "skills",
    "tests",
    "theme",
    "tray",
    "updates",
)
DEFAULT_FEATURES = ("tests",)
# uv picks the interpreter from .python-version; pin the newest tested CPython so a
# generated project never silently runs on an untested one (F00 finding: uv chose 3.14).
PYTHON_PIN = "3.13"
REQUIRES_PYTHON = ">=3.11"
_WINDOWS_RESERVED = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_RESERVED_DISTRIBUTIONS = frozenset({"neutralino", "neutralino-python", "websockets", "pip", "uv"})
_DIST_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
_MAX_PACKAGE = 64


def distribution_name(text: str) -> str:
    """A PEP 503-normalized distribution name from a free-form name
    ("My App" -> "my-app"); accents are folded to ASCII."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")[:64].strip("-")
    return name or "app"


def package_name(dist: str) -> str:
    """The import name for distribution ``dist``: ``-`` to ``_``, made a valid
    identifier that is no keyword and shadows no standard-library module."""
    name = dist.replace("-", "_")
    if not name.isidentifier() or keyword.iskeyword(name) or name[0].isdigit():
        name = f"app_{name}"
    if name in sys.stdlib_module_names or name in ("neutralino", "websockets"):
        name = f"{name}_app"
    return name


@dataclass(frozen=True)
class ApplicationSpec:
    """What to generate. Build it with :meth:`create`, which normalizes and
    validates; the dataclass itself is immutable."""

    display_name: str
    dist_name: str
    package: str
    app_id: str
    version: str = "0.1.0"
    template: str = DEFAULT_TEMPLATE
    features: tuple[str, ...] = ()
    updates_repo: str | None = None
    width: int = 900
    height: int = 640
    python_pin: str = PYTHON_PIN
    requires_python: str = REQUIRES_PYTHON

    @classmethod
    def create(
        cls,
        name: str,
        *,
        template: str = DEFAULT_TEMPLATE,
        app_id: str | None = None,
        dist_name: str | None = None,
        version: str = "0.1.0",
        features: tuple[str, ...] | list[str] | None = None,
        updates_repo: str | None = None,
        width: int = 900,
        height: int = 640,
    ) -> ApplicationSpec:
        title = check_name(name)
        dist = dist_name if dist_name is not None else distribution_name(title)
        spec = cls(
            display_name=title,
            dist_name=dist,
            package=package_name(dist),
            app_id=app_id or "org.example." + (re.sub(r"[^a-z0-9]", "", dist) or "app"),
            version=version,
            template=template,
            features=tuple(
                sorted(
                    dict.fromkeys(
                        features
                        if features is not None
                        else (DEFAULT_FEATURES if template in PACKAGE_TEMPLATES else ())
                    )
                )
            ),
            updates_repo=updates_repo,
            width=width,
            height=height,
        )
        spec.validate()
        return spec

    def with_changes(self, **changes: Any) -> ApplicationSpec:
        spec = replace(self, **changes)
        spec.validate()
        return spec

    def validate(self) -> None:
        """Raise ``ValidationError`` naming the first invalid field."""
        check_name(self.display_name)
        if not _DIST_RE.fullmatch(self.dist_name) or "--" in self.dist_name:
            raise ValidationError(
                f"distribution name {self.dist_name!r}: lowercase letters, digits and single "
                "hyphens, 1-64 characters, starting and ending with a letter or digit"
            )
        if self.dist_name in _RESERVED_DISTRIBUTIONS:
            raise ValidationError(f"distribution name {self.dist_name!r} is reserved")
        p = self.package
        if (
            not p.isidentifier()
            or not p.isascii()
            or keyword.iskeyword(p)
            or p in sys.stdlib_module_names
            or p in ("neutralino", "websockets")
            or len(p) > _MAX_PACKAGE
            or p.lower() in _WINDOWS_RESERVED
        ):
            raise ValidationError(
                f"package name {p!r} is not usable: it must be an ASCII Python identifier, "
                "no keyword, no standard-library or SDK module and no Windows device name"
            )
        if self.dist_name in _WINDOWS_RESERVED:
            raise ValidationError(f"{self.dist_name!r} is a Windows device name")
        validate_app_id(self.app_id)
        validate_semver(self.version)
        if self.template not in TEMPLATES:
            raise ValidationError(
                f"template {self.template!r}: choose one of {', '.join(TEMPLATES)}"
            )
        unknown = sorted(set(self.features) - set(FEATURES))
        if unknown:
            raise ValidationError(f"feature {unknown[0]!r}: choose from {', '.join(FEATURES)}")
        if self.features and self.template not in PACKAGE_TEMPLATES:
            raise ValidationError(f"features need a Python package template, not {self.template}")
        if self.updates_repo is not None:
            validate_repository(self.updates_repo)
        if not (200 <= self.width <= 10000 and 150 <= self.height <= 10000):
            raise ValidationError("window size must be 200-10000 x 150-10000 pixels")
        if not re.fullmatch(r"3\.\d{1,2}", self.python_pin):
            raise ValidationError(f"Python pin {self.python_pin!r} must look like 3.13")

    def as_dict(self) -> dict[str, Any]:
        return {
            "display_name": self.display_name,
            "dist_name": self.dist_name,
            "package": self.package,
            "app_id": self.app_id,
            "version": self.version,
            "template": self.template,
            "features": list(self.features),
            "updates_repo": self.updates_repo,
            "width": self.width,
            "height": self.height,
            "python_pin": self.python_pin,
            "requires_python": self.requires_python,
        }
