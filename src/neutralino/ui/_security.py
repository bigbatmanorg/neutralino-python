"""Native permission profiles for the Python UI facade (spec 17, ADR-006/017).

A profile picks the ``nativeAllowList`` of the application's runtime:

* ``"restricted"``: the routes the SDK needs at start-up and for RPC in both
  directions (:data:`neutralino.config.SDK_NATIVE_ALLOW_LIST`) plus
  ``window.setTitle`` for :meth:`ui.Window.set_title`. Tested on the real
  runtime; the default of the ``neutralino init`` UI templates.
* ``"trusted"``: ``"restricted"`` plus the routes of every typed desktop
  helper (:func:`ui.desktop_routes`): dialogs, notifications, clipboard,
  ``os.open``, window geometry, full screen and icon. No ``os.execCommand``,
  ``os.spawnProcess``, ``filesystem.*``, ``storage.*`` or ``computer.*``.
* ``"custom"``: the explicit ``native_allow_list=`` (a list of routes, or
  ``"*"`` for upstream's everything-allowed behaviour).

Without a profile (``profile=None``) the facade keeps the core SDK's
behaviour unchanged: ``native_allow_list`` as given, else the config's own
lists, else the core least-privilege default.

Upstream has one permission policy per runtime: the page *and* the Python
extension connection get exactly the same list (ADR-006). A profile limits
what injected page script can reach through ``Neutralino.*``; it is not a
sandbox for Python, which keeps every privilege of its process.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal, get_args

from .. import config as config_mod
from ..errors import ValidationError
from ._desktop import desktop_routes

__all__ = [
    "NATIVE_PROFILES",
    "RESTRICTED_ROUTES",
    "TRUSTED_ROUTES",
    "NativeProfile",
    "profile_routes",
    "resolve_native_profile",
]

NativeProfile = Literal["restricted", "trusted", "custom"]
NATIVE_PROFILES: Final[tuple[str, ...]] = get_args(NativeProfile)

# The UI engine's own native use: the core SDK minimum (app.broadcast and
# extensions.getStats for the backend; extensions.dispatch for page -> Python;
# app.exit for the graceful stop) and window.setTitle (Window.set_title).
RESTRICTED_ROUTES: Final[tuple[str, ...]] = tuple(
    sorted({*config_mod.SDK_NATIVE_ALLOW_LIST, "window.setTitle"})
)
TRUSTED_ROUTES: Final[tuple[str, ...]] = tuple(sorted({*RESTRICTED_ROUTES, *desktop_routes()}))


def profile_routes(profile: NativeProfile) -> list[str]:
    """The native routes of ``"restricted"`` or ``"trusted"`` (a new list).

    Use it to build a ``"custom"`` list on top of a profile::

        ui.Application(profile="custom",
                       native_allow_list=[*ui.profile_routes("restricted"), "os.open"])
    """
    if profile == "restricted":
        return list(RESTRICTED_ROUTES)
    if profile == "trusted":
        return list(TRUSTED_ROUTES)
    raise ValidationError(
        f"profile {profile!r} has no fixed routes; one of 'restricted', 'trusted'"
        + (" ('custom' uses native_allow_list=)" if profile == "custom" else "")
    )


def _has_user_lists(cfg: Mapping[str, Any] | None) -> bool:
    return cfg is not None and config_mod._has_user_lists(cfg)  # pyright: ignore[reportPrivateUsage]


def resolve_native_profile(
    profile: NativeProfile | None,
    native_allow_list: Sequence[str] | str | None,
    cfg: Mapping[str, Any] | None,
) -> Sequence[str] | str | None:
    """Validate ``profile`` with ``native_allow_list`` and the app config and
    return the ``native_allow_list`` for the core application."""
    if profile is None:
        return native_allow_list
    if profile not in NATIVE_PROFILES:
        raise ValidationError(f"profile must be one of {list(NATIVE_PROFILES)} or None")
    if profile == "custom":
        if native_allow_list is None:
            raise ValidationError(
                "profile='custom' needs native_allow_list=[...] (or '*'); build on a profile "
                "with ui.profile_routes('restricted')"
            )
        return native_allow_list
    if native_allow_list is not None:
        raise ValidationError(
            f"profile={profile!r} fixes the native allow list; for extra routes use "
            f"profile='custom', native_allow_list=[*ui.profile_routes({profile!r}), ...]"
        )
    if _has_user_lists(cfg):
        raise ValidationError(
            f"the config sets nativeAllowList/nativeBlockList and profile={profile!r} sets "
            "another list; set the native permissions in one place"
        )
    return profile_routes(profile)
