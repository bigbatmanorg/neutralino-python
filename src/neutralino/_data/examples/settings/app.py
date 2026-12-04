"""Workspace / Settings: profile, password, notifications, appearance and a raw config.

Run: uv run python examples/workspace/settings/app.py

One ``Tabs`` layout; every value is validated by Python, shown on its own field when it is
refused, and saved to a JSON file with an atomic replace (a corrupt or invalid file is
ignored on load). Profile: name and e-mail with a live initials avatar. Security: the
strength meter is scored by Python while you type, and "Change password" checks the current
password (only a salted PBKDF2 hash is kept, in memory), the strength and the confirmation.
Notifications: a ``ui.blocks.SettingsPanel`` whose switches save at once. Appearance: colour
scheme, theme colour and a free accent colour. Advanced: the raw configuration in a
``JsonInput`` validated key by key (all or nothing), the data paths, and "Reset data" behind a
confirmation.

The settings file lives in a temporary directory unless ``path`` is given
(``python app.py settings.json`` keeps it between runs).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from neutralino import ui

DEMO_PASSWORD = "Demo#2026"  # the seeded "current password" of the demo account
COLORS = ["blue", "cyan", "teal", "green", "lime", "yellow", "orange", "red", "pink", "grape",
          "violet", "indigo"]  # fmt: skip
SCHEMES = ["light", "dark", "auto"]
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
PASSWORD_RULES = [
    ("length", re.compile(r".{8,}"), "At least 8 characters"),
    ("number", re.compile(r"[0-9]"), "Includes number"),
    ("lower", re.compile(r"[a-z]"), "Includes lowercase letter"),
    ("upper", re.compile(r"[A-Z]"), "Includes uppercase letter"),
    ("special", re.compile(r"[^A-Za-z0-9]"), "Includes special symbol"),
]
NOTIFICATIONS = [
    ("orders", "New orders", "When a customer places an order", True),
    ("tasks", "Task assignments", "When a task is assigned to you", True),
    ("inbox", "Inbox messages", "Mentions and replies", False),
    ("reports", "Weekly report", "A summary every Monday", False),
]
DEFAULT_CONFIG: dict[str, Any] = {
    "language": "en", "date_format": "YYYY-MM-DD", "autosave_minutes": 5, "telemetry": False,
}  # fmt: skip
CONFIG_CHOICES = {
    "language": ["en", "de", "fr"],
    "date_format": ["YYYY-MM-DD", "DD.MM.YYYY", "MM/DD/YYYY"],
}


def section(value: object) -> dict[str, Any]:
    """``value`` as a string-keyed dict, or ``{}`` when it is anything else."""
    if not isinstance(value, dict):
        return {}
    return {str(k): v for k, v in cast("dict[Any, Any]", value).items()}


def defaults() -> dict[str, Any]:
    return {
        "profile": {"name": "Alex Morgan", "email": "alex.morgan@example.com"},
        "notifications": {key: on for key, _, _, on in NOTIFICATIONS},
        "appearance": {"color_scheme": "auto", "primary": "blue", "accent": "#7950f2"},
        "config": dict(DEFAULT_CONFIG),
        "password_changed": None,
    }


def initials(name: str) -> str:
    parts = [p for p in re.split(r"\s+", name.strip()) if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def validate_profile(name: str, email: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not 2 <= len(name.strip()) <= 40:
        errors["name"] = "2 to 40 characters"
    if not EMAIL.match(email.strip()):
        errors["email"] = "Enter a valid e-mail address"
    return errors


def validate_appearance(scheme: str, primary: str, accent: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    if scheme not in SCHEMES:
        errors["color_scheme"] = "light, dark or auto"
    if primary not in COLORS:
        errors["primary"] = "Not a theme colour"
    if not HEX.match(accent):
        errors["accent"] = "Use #rrggbb"
    return errors


def validate_config(data: object) -> dict[str, str]:
    if not isinstance(data, dict):
        return {"_": "Expected a JSON object"}
    cfg = section(cast("object", data))
    errors = {k: "Unknown key" for k in cfg if k not in DEFAULT_CONFIG}
    for key, choices in CONFIG_CHOICES.items():
        if key in cfg and cfg[key] not in choices:
            errors[key] = "One of: " + ", ".join(choices)
    minutes = cfg.get("autosave_minutes", 5)
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 60:
        errors["autosave_minutes"] = "Whole number 1 to 60"
    if "telemetry" in cfg and not isinstance(cfg["telemetry"], bool):
        errors["telemetry"] = "true or false"
    return errors


def score_password(password: str) -> dict[str, Any]:
    """Strength 0-100 and the requirement checklist."""
    checks = [
        {"key": k, "label": label, "meets": bool(rx.search(password))}
        for k, rx, label in PASSWORD_RULES
    ]
    missing = sum(not c["meets"] for c in checks)
    strength = round(max(100 - missing * 100 / (len(checks) + 1), 0), 1) if password else 0
    return {"strength": strength, "checks": checks}


class Settings:
    """The settings and where they are kept: one JSON file, replaced atomically."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._salt = secrets.token_bytes(16)
        self._hash = self._digest(DEMO_PASSWORD)
        self.profile: dict[str, Any]
        self.notifications: dict[str, bool]
        self.appearance: dict[str, str]
        self.config: dict[str, Any]
        self.password_changed: str | None
        self._load()

    def _digest(self, password: str) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), self._salt, 20_000)

    def _apply(self, data: dict[str, Any]) -> None:
        self.profile = dict(data["profile"])
        self.notifications = dict(data["notifications"])
        self.appearance = dict(data["appearance"])
        self.config = dict(data["config"])
        self.password_changed = data["password_changed"]

    def _load(self) -> None:
        data = defaults()
        try:
            saved = section(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            saved = {}
        self._merge(data, saved)
        self._apply(data)

    @staticmethod
    def _merge(data: dict[str, Any], saved: dict[str, Any]) -> None:
        """Take each saved section only when it validates; anything else keeps its default."""
        p, a, n, c = (
            section(saved.get(k)) for k in ("profile", "appearance", "notifications", "config")
        )
        if p and not validate_profile(str(p.get("name", "")), str(p.get("email", ""))):
            data["profile"] = {"name": p["name"], "email": p["email"]}
        merged = {**data["appearance"], **a}
        if a and not validate_appearance(
            *(str(merged[k]) for k in ("color_scheme", "primary", "accent"))
        ):
            data["appearance"] = merged
        if n and n.keys() <= data["notifications"].keys():
            data["notifications"] |= {k: v for k, v in n.items() if isinstance(v, bool)}
        if c and not validate_config(c):
            data["config"] = {**DEFAULT_CONFIG, **c}
        if isinstance(saved.get("password_changed"), str):
            data["password_changed"] = saved["password_changed"]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        body = {
            "profile": self.profile, "notifications": self.notifications,
            "appearance": self.appearance, "config": self.config,
            "password_changed": self.password_changed,
        }  # fmt: skip
        tmp.write_text(json.dumps(body, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def change_password(self, current: str, new: str, confirm: str) -> dict[str, str]:
        """Errors by field, or ``{}`` after the change (only a salted hash is kept)."""
        errors: dict[str, str] = {}
        if not hmac.compare_digest(self._digest(current), self._hash):
            errors["current"] = "Current password is wrong"
        missing = [c["label"].lower() for c in score_password(new)["checks"] if not c["meets"]]
        if missing:
            errors["new"] = "Missing: " + ", ".join(missing)
        elif new == current:
            errors["new"] = "Must differ from the current password"
        if new != confirm:
            errors["confirm"] = "Passwords do not match"
        if not errors:
            self._hash = self._digest(new)
            self.password_changed = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.save()
        return errors

    def reset(self) -> None:
        self._apply(defaults())
        self._hash = self._digest(DEMO_PASSWORD)
        self.path.unlink(missing_ok=True)

    def paths(self) -> list[tuple[str, str, bool]]:
        return [
            ("Settings file", str(self.path), self.path.exists()),
            ("Settings folder", str(self.path.parent), self.path.parent.exists()),
            ("Temp folder", tempfile.gettempdir(), True),
        ]


def build(app: ui.Application | ui.AsyncApplication, path: Path | None = None) -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="neutralino-settings-")) if path is None else path.parent
    settings = Settings(path or root / "settings.json")

    # ----------------------------------------------------------- profile
    def type_name(ev: ui.ChangeEvent[str]) -> None:
        avatar.update(text=initials(ev.value or ""))

    def save_profile(ev: ui.Event) -> None:
        name, email = str(name_input.value or ""), str(email_input.value or "")
        errors = validate_profile(name, email)
        name_input.update(error=errors.get("name", ""))
        email_input.update(error=errors.get("email", ""))
        if errors:
            profile_status.update(text="not saved: fix the marked fields")
            return
        settings.profile = {"name": name.strip(), "email": email.strip()}
        settings.save()
        profile_status.update(text=f"saved {settings.profile['name']}")

    # ---------------------------------------------------------- security
    def type_password(ev: ui.ChangeEvent[str]) -> None:
        result = score_password(ev.value or "")
        strength.update(value=result["strength"])
        checklist.update(
            text="\n".join(
                ("[x] " if c["meets"] else "[ ] ") + c["label"] for c in result["checks"]
            )
        )

    def change_password(ev: ui.Event) -> None:
        errors = settings.change_password(
            str(current.value or ""), str(new.value or ""), str(confirm.value or "")
        )
        current.update(error=errors.get("current", ""))
        new.update(error=errors.get("new", ""))
        confirm.update(error=errors.get("confirm", ""))
        if errors:
            security_status.update(text="password not changed")
            return
        for field in (current, new, confirm):
            field.update(value="")
        security_status.update(text=f"password changed {settings.password_changed}")

    # ----------------------------------------------------- notifications
    def toggled(ev: ui.blocks.SettingsEvent) -> None:
        for key in ev.changed:
            settings.notifications[key] = bool(ev.values[key])
        settings.save()
        active = sum(settings.notifications.values())
        notify_status.update(text=f"{active} of {len(NOTIFICATIONS)} notifications on")

    # --------------------------------------------------------- appearance
    def save_appearance(ev: ui.Event) -> None:
        values = (str(scheme.value or ""), str(primary.value or ""), str(accent.value or ""))
        errors = validate_appearance(*values)
        accent.update(error=errors.get("accent", ""))
        if errors:
            appearance_status.update(text="not saved: " + "; ".join(errors.values()))
            return
        settings.appearance = {
            "color_scheme": values[0], "primary": values[1], "accent": values[2].lower(),
        }  # fmt: skip
        settings.save()
        appearance_status.update(text=f"saved {values[0]}, {values[1]}, {values[2].lower()}")

    # ----------------------------------------------------------- advanced
    def save_config(ev: ui.Event) -> None:
        try:
            data = json.loads(str(config_input.value or ""))
        except ValueError as err:
            config_input.update(error=f"Not valid JSON: {err}")
            advanced_status.update(text="config not saved")
            return
        errors = validate_config(data)
        if errors:
            config_input.update(error="; ".join(f"{k}: {m}" for k, m in errors.items()))
            advanced_status.update(text="config not saved")
            return
        config_input.update(error="")
        settings.config = {**DEFAULT_CONFIG, **data}
        settings.save()
        advanced_status.update(text="config saved")

    async def reset_data(ev: ui.Event) -> None:
        if not await app.main_window.confirm(
            "Reset data", "Restore every setting to its default?", confirm_label="Reset"
        ):
            advanced_status.update(text="reset cancelled")
            return
        settings.reset()
        show_all()
        advanced_status.update(text="data reset to defaults")

    def show_all() -> None:
        name_input.update(value=settings.profile["name"], error="")
        email_input.update(value=settings.profile["email"], error="")
        avatar.update(text=initials(settings.profile["name"]))
        panel.set_values(dict(settings.notifications), notify=False)
        scheme.update(value=settings.appearance["color_scheme"])
        primary.update(value=settings.appearance["primary"])
        accent.update(value=settings.appearance["accent"], error="")
        config_input.update(value=json.dumps(settings.config, indent=2), error="")
        paths.update(data=paths_table())

    def paths_table() -> dict[str, Any]:
        return {
            "head": ["What", "Path", "Exists"],
            "body": [[a, b, "yes" if c else "no"] for a, b, c in settings.paths()],
        }

    with app.page("/"), ui.Stack(gap="md", p="md"):
        ui.Title("Settings", order=3)
        with ui.Tabs(value="profile"):
            with ui.TabsList():
                for key, label in (
                    ("profile", "Profile"), ("security", "Security"),
                    ("notifications", "Notifications"), ("appearance", "Appearance"),
                    ("advanced", "Advanced"),
                ):  # fmt: skip
                    ui.TabsTab(value=key, label=label)
            with (
                ui.TabsPanel(value="profile"),
                ui.Stack(gap="sm", p="md", styles={"maxWidth": 420}),
            ):
                avatar = ui.Avatar(text=initials(settings.profile["name"]), size="lg")
                name_input = ui.TextInput(
                    label="Name", value=settings.profile["name"], on_change=type_name
                )
                email_input = ui.TextInput(label="E-mail", value=settings.profile["email"])
                save_profile_button = ui.Button("Save profile", on_click=save_profile)
                profile_status = ui.Text("", size="sm", dimmed=True)
            with (
                ui.TabsPanel(value="security"),
                ui.Stack(gap="sm", p="md", styles={"maxWidth": 420}),
            ):
                ui.Text(f"Demo account password: {DEMO_PASSWORD}", size="xs", dimmed=True)
                current = ui.PasswordInput(label="Current password")
                new = ui.PasswordInput(label="New password", on_change=type_password)
                strength = ui.Progress(value=0, aria_label="password strength")
                checklist = ui.Text("", size="xs", styles={"white-space": "pre-line"})
                confirm = ui.PasswordInput(label="Confirm new password")
                change_button = ui.Button("Change password", on_click=change_password)
                security_status = ui.Text("", size="sm", dimmed=True)
            with (
                ui.TabsPanel(value="notifications"),
                ui.Stack(gap="sm", p="md", styles={"maxWidth": 520}),
            ):
                panel = ui.blocks.SettingsPanel(
                    [
                        ui.blocks.SettingSpec(
                            key=key,
                            label=title,
                            description=desc,
                            default=settings.notifications[key],
                        )
                        for key, title, desc, _ in NOTIFICATIONS
                    ],
                    title="Notify me about",
                    on_change=toggled,
                )  # fmt: skip
                notify_status = ui.Text("", size="sm", dimmed=True)
            with (
                ui.TabsPanel(value="appearance"),
                ui.Stack(gap="sm", p="md", styles={"maxWidth": 420}),
            ):
                scheme = ui.SegmentedControl(
                    value=settings.appearance["color_scheme"], data=SCHEMES
                )
                primary = ui.Select(
                    label="Theme colour", value=settings.appearance["primary"], data=COLORS
                )
                accent = ui.ColorInput(label="Accent colour", value=settings.appearance["accent"])
                save_appearance_button = ui.Button("Save appearance", on_click=save_appearance)
                appearance_status = ui.Text("", size="sm", dimmed=True)
            with (
                ui.TabsPanel(value="advanced"),
                ui.Stack(gap="sm", p="md", styles={"maxWidth": 560}),
            ):
                config_input = ui.JsonInput(
                    label="Configuration", value=json.dumps(settings.config, indent=2),
                    min_rows=6, autosize=True,
                )  # fmt: skip
                save_config_button = ui.Button("Save configuration", on_click=save_config)
                paths = ui.Table(data=paths_table(), striped=True)
                reset_button = ui.Button("Reset data", color="red", variant="light",
                                         on_click=reset_data)  # fmt: skip
                advanced_status = ui.Text("", size="sm", dimmed=True)
    return {
        "settings": settings, "avatar": avatar, "name": name_input, "email": email_input,
        "save_profile": save_profile_button, "profile_status": profile_status,
        "current": current, "new": new, "confirm": confirm, "strength": strength,
        "checklist": checklist, "change": change_button, "security_status": security_status,
        "panel": panel, "notify_status": notify_status, "scheme": scheme, "primary": primary,
        "accent": accent, "save_appearance": save_appearance_button,
        "appearance_status": appearance_status, "config": config_input,
        "save_config": save_config_button, "paths": paths, "reset": reset_button,
        "advanced_status": advanced_status,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    """``app.py [SETTINGS_FILE]``: without a file the settings live in a temporary folder."""
    args = sys.argv[1:] if argv is None else argv
    app = ui.AsyncApplication(
        title="Settings", width=760, height=720, app_id="neutralino_workspace_settings",
        profile="restricted",
    )  # fmt: skip
    build(app, Path(args[0]).resolve() if args else None)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
