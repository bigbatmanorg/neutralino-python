"""P06.03 pattern examples (``examples/patterns/*.py``, config and desktop groups) on the
real runtime.

Each example is loaded from its file and its ``build(app)`` page is driven in a real
window under the private Xvfb the way a user would (click, type, key presses through
the page driver); the assertions are observable effects: text in the page, files and
database rows on disk, events Python received. Nothing leaves the sandbox: the HTTP
and updater examples talk to a loopback server the example starts itself.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import logging as std_logging
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import NativeError, ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until
from tests.ui.test_native_examples_native import (
    click,
    enter,
    make_app,
    running,
    shown,
    wait_shown,
)

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
PATTERNS = REPO / "examples" / "patterns"


def load_example(name: str) -> ModuleType:
    """Import ``examples/patterns/<name>.py`` as written (nothing runs on import)."""
    spec = importlib.util.spec_from_file_location(f"p06_pattern_{name}", PATTERNS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def live_tasks() -> set[asyncio.Task[Any]]:
    me = asyncio.current_task()
    return {t for t in asyncio.all_tasks() if not t.done() and t is not me}


async def alert_shows(w: ui.Window, comp: ui.Component, want: str) -> None:
    """An alert exists in the page only while visible: wait for it, then for its text."""
    await present(w, comp, True)
    await wait_shown(w, comp, want)


async def present(w: ui.Window, comp: ui.Component, want: bool) -> None:
    """Wait until the component is (or is no longer) in the page's DOM."""
    await drive(w.session, "waitExists", id=comp.id, present=want, timeout=10000)


async def settled(w: ui.Window) -> None:
    await w.session.drain()


async def pick(w: ui.Window, comp: ui.Component, label: str) -> None:
    """Choose an option of a Select as a user does and wait until Python holds it."""
    await drive(w.session, "chooseOption", id=comp.id, label=label)
    await until(lambda: comp.value == label, timeout=10)


# ================================================================ feature flags
async def test_feature_flags_stable_rollout_and_live_change(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("feature_flags")
    app = make_app(sandbox, runtime_bin, "flags")
    c = ex.build(app)
    # The bucket is a stable SHA-256 value, not Python's per-process hash().
    pinned = {u: ex.bucket(u, ex.FLAG) for u in ex.USERS}
    assert pinned == {"alice": 41, "bob": 51, "carol": 4, "dave": 62, "erin": 84}, pinned
    async with running(app) as w:
        await wait_shown(w, c["everyone"], "Rollout: alice")
        # 50 %: exactly the users whose bucket is under 50 are in
        want = {u: pinned[u] < 50 for u in ex.USERS}
        await present(w, c["panel"], want["alice"])
        text = await shown(w, c["everyone"])
        for u, on in want.items():
            assert f"{u} {'on' if on else 'off'}" in text
        # the same user, after switching users and back, gets the same answer
        for u in ex.USERS:
            if c["who"].value != u:
                await pick(w, c["who"], u)
            await present(w, c["panel"], want[u])
        # live flag change: 100 % puts everyone in, 0 % nobody, the kill switch overrides
        await drive(w.session, "clickText", selector="label", text="100")
        await until(lambda: c["flags"].value[ex.FLAG]["rollout"] == 100, timeout=10)
        for u in ex.USERS:
            if c["who"].value != u:
                await pick(w, c["who"], u)
            await present(w, c["panel"], True)
        await drive(w.session, "clickText", selector="label", text="0")
        await until(lambda: c["flags"].value[ex.FLAG]["rollout"] == 0, timeout=10)
        await settled(w)
        await present(w, c["panel"], False)
        c["set_flag"](ex.FLAG, rollout=100)  # from Python (a console, a file, a service)
        await settled(w)
        await present(w, c["panel"], True)
        await click(w, c["kill"])
        await until(lambda: c["flags"].value[ex.FLAG]["enabled"] is False, timeout=10)
        await settled(w)
        await present(w, c["panel"], False)
        assert "alice off" in await shown(w, c["everyone"])


# ===================================================================== i18n
async def test_texts_i18n_switch_without_reload_and_fallbacks(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("texts_i18n")
    app = make_app(sandbox, runtime_bin, "i18n")
    c = ex.build(app)
    # lookup order: locale, default locale, the key itself
    assert ex.translate("de", "items", count=2) == "Du hast 2 neue Nachrichten"
    assert ex.translate("fr", "items", count=2) == "You have 2 new messages"
    assert ex.translate("fr", "only_english") == ex.CATALOGUES["en"]["only_english"]
    assert ex.translate("xx", "title") == "Welcome"
    assert ex.translate("de", "nope") == "nope"
    async with running(app) as w:
        await wait_shown(w, c["greeting"], "Hello, Ada!")
        generation = await drive(w.session, "generation")
        await drive(w.session, "clickText", selector="label", text="de")
        await wait_shown(w, c["greeting"], "Hallo, Ada!")
        assert await shown(w, c["title"]) == "Willkommen"
        assert await shown(w, c["items"]) == "Du hast 3 neue Nachrichten"
        await drive(w.session, "clickText", selector="label", text="fr")
        await wait_shown(w, c["greeting"], "Bonjour, Ada !")
        assert await shown(w, c["title"]) == "Bienvenue"
        # missing in French: the English text; unknown everywhere: the key
        assert await shown(w, c["items"]) == "You have 3 new messages"
        assert await shown(w, c["missing"]) == "no.such.key"
        # the page was patched, not reloaded
        assert await drive(w.session, "generation") == generation
        c["locale"].set("en")  # from Python as well
        await wait_shown(w, c["title"], "Welcome")


# ===================================================================== roles
async def test_roles_permissions_python_rechecks_every_write(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("roles_permissions")
    app = make_app(sandbox, runtime_bin, "roles")
    c = ex.build(app)
    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["listing"], "first note")
        # viewer: the buttons are disabled (ui.Button disabled=...), the admin panel is absent
        assert isinstance(c["add"], ui.Button)
        assert c["add"].disabled == True and c["remove"].disabled == True  # noqa: E712
        assert await drive(s, "attr", id=c["add"].id, name="disabled") is not None
        await present(w, c["admin_panel"], False)
        # a bypassed UI: the page calls the exposed function itself, Python says FORBIDDEN
        for method, params in (("add_note", {"text": "x"}), ("delete_note", {"index": 0})):
            r = await drive(s, "sendRaw", method=method, params=params)
            assert r["ok"] is False and r["code"] == "FORBIDDEN", r
        # a forged click event (the button is disabled in the page) changes nothing either
        await drive(s, "sendRaw", method="ui_internal.events", params={
            "generation": await drive(s, "generation"),
            "events": [{"eid": "forged1", "id": c["remove"].id, "name": "click", "payload": {}}],
        })  # fmt: skip
        await settled(w)
        assert c["notes"] == ["first note"]
        # editor may write but not delete
        await drive(s, "clickText", selector="label", text="editor")
        await until(lambda: c["role"].value == "editor", timeout=10)
        await until(lambda: c["add"].disabled == False, timeout=10)  # noqa: E712
        assert c["remove"].disabled == True  # noqa: E712
        await click(w, c["add"])
        await wait_shown(w, c["status"], "add done")
        assert c["notes"] == ["first note", "note 2"]
        r = await drive(s, "sendRaw", method="delete_note", params={"index": 0})
        assert r["ok"] is False and r["code"] == "FORBIDDEN"
        assert c["notes"] == ["first note", "note 2"]
        # admin: everything, plus the panel
        await drive(s, "clickText", selector="label", text="admin")
        await until(lambda: c["role"].value == "admin", timeout=10)
        await drive(s, "waitExists", id=c["admin_panel"].id)
        await click(w, c["remove"])
        await wait_shown(w, c["status"], "delete done")
        assert c["notes"] == ["first note"]
        r = await drive(s, "sendRaw", method="delete_note", params={"index": 0})
        assert r["ok"] is True and c["notes"] == []
        # back to viewer: the panel goes, the handlers refuse again
        await drive(s, "clickText", selector="label", text="viewer")
        await until(lambda: c["role"].value == "viewer", timeout=10)
        await drive(s, "waitExists", id=c["admin_panel"].id, present=False)
        r = await drive(s, "sendRaw", method="add_note", params={"text": "again"})
        assert r["code"] == "FORBIDDEN" and c["notes"] == []


# ===================================================================== theme
async def test_theme_from_backend_live_scope_palette_and_rejection(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("theme_from_backend")
    app = make_app(sandbox, runtime_bin, "theme")
    c = ex.build(app)
    shades = ex.palette_from("#e8590c")
    assert len(shades) == 10 and shades[6] == "#e8590c" and shades[0] > shades[9]
    async with running(app) as w:
        s = w.session
        before = dict(app.theme)
        await drive(s, "waitText", id=c["status"].id, text="default theme")
        # global: the palette generated from one colour becomes the primary colour
        await click(w, c["apply"])
        await wait_shown(w, c["status"], "applied #e8590c to all windows")
        assert app.theme["primaryColor"] == "brand" and app.theme["colors"]["brand"] == shades
        await until(lambda: _is(s, "--mantine-color-brand-6", "#e8590c"), timeout=10)
        # a changed colour applies live again
        await enter(w, c["colour"], "#0b7285")
        await click(w, c["apply"])
        await wait_shown(w, c["status"], "applied #0b7285 to all windows")
        await until(lambda: _is(s, "--mantine-color-brand-6", "#0b7285"), timeout=10)
        # invalid tokens are rejected before anything reaches the page
        applied = dict(app.theme)
        for bad in ("red", "#12", "url(javascript:1)"):
            await enter(w, c["colour"], bad)
            await click(w, c["apply"])
            await wait_shown(w, c["status"], f"rejected {bad!r}")
            assert app.theme == applied
        with pytest.raises(Exception, match="unknown theme keys"):
            app.set_theme({"nope": 1})
        assert app.theme == applied
        assert before["primaryColor"] != applied["primaryColor"]
        # one window only: the dark scheme here, the application theme stays light
        await enter(w, c["colour"], "#0b7285")
        await drive(s, "clickText", selector="label", text="this window")
        await until(lambda: c["scope"].value == "this window", timeout=10)
        await drive(s, "clickText", selector="label", text="dark")
        await until(lambda: c["scheme"].value == "dark", timeout=10)
        await click(w, c["apply"])
        await wait_shown(w, c["status"], "applied #0b7285 to this window")
        await until(
            lambda: _page_is(s, "htmlAttr", "data-mantine-color-scheme", "dark"), timeout=10
        )
        assert app.theme["colorScheme"] == applied["colorScheme"] != "dark"


async def _page_is(s: Any, op: str, key: str, want: str, **more: Any) -> bool:
    return str(await drive(s, op, name=key, **more)).lower() == want


async def _is(s: Any, name: str, want: str) -> bool:
    return await _page_is(s, "cssVar", name, want)


# ================================================================ navigation
async def test_navigation_from_backend_icons_badges_and_live_items(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("navigation_from_backend")
    app = make_app(sandbox, runtime_bin, "navigation")
    c = ex.build(app)
    navs, set_item = c["navs"], c["set_item"]
    assert ex.icon_for("mail") == "inbox" and ex.icon_for("nope") == ex.icon_for(None) == "circle"
    async with running(app) as w:
        s = w.session
        home = navs["home"]
        await drive(s, "waitExists", id=home.links["home"].id)
        # hidden items are not rendered; unknown icon names fall back to the circle icon
        await present(w, home.links["admin"], False)
        assert navs["home"].icons["admin"].name == "circle"
        assert navs["home"].icons["inbox"].name == "inbox"
        await wait_shown(w, home.badges["inbox"], "3")
        # a click navigates the window
        await click(w, home.links["inbox"])
        await until(lambda: w.route == "/inbox", timeout=10)
        inbox = navs["inbox"]
        await drive(s, "waitExists", id=inbox.links["inbox"].id)
        await wait_shown(w, inbox.badges["inbox"], "3")
        # live updates reach the rendered page: badge, disabled, hidden, icon
        set_item("inbox", badge="7")
        await wait_shown(w, inbox.badges["inbox"], "7")
        set_item("inbox", badge="")
        await present(w, inbox.badges["inbox"], False)
        set_item("admin", hidden=False)
        await present(w, inbox.links["admin"], True)
        assert inbox.icons["admin"].name == "circle"
        set_item("admin", icon="gear")
        await until(lambda: inbox.icons["admin"].name == "settings", timeout=10)
        set_item("reports", disabled=True)
        await until(
            lambda: _page_is(s, "attr", "data-disabled", "true", id=inbox.links["reports"].id),
            timeout=10,
        )
        await click(w, inbox.links["reports"])  # a disabled link does not navigate
        await settled(w)
        assert w.route == "/inbox"
        set_item("reports", disabled=False)
        await click(w, inbox.links["reports"])
        await until(lambda: w.route == "/reports", timeout=10)
        # the actions menu lists the same destinations (and follows hidden)
        reports = navs["reports"]
        await drive(s, "waitExists", id=reports.trigger.id)
        await click(w, reports.trigger)
        await drive(s, "waitSelector", selector='[role="menuitem"]', text="Home")
        await drive(s, "clickText", selector='[role="menuitem"]', text="Home")
        await until(lambda: w.route == "/", timeout=10)


# ================================================================ shortcuts
async def test_keyboard_shortcuts_rebind_conflicts_mod_mapping_and_palette(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("keyboard_shortcuts")
    app = make_app(sandbox, runtime_bin, "shortcuts")
    c = ex.build(app)
    done: list[str] = c["performed"]
    # mod key mapping: Ctrl on Linux/Windows, Cmd on macOS (the binding is stored as "mod")
    assert ex.display("mod+shift+n") == "Ctrl+Shift+N"
    assert ex.display("mod+shift+n", mac=True) == "⌘⇧N" and ex.display("mod+s", mac=True) == "⌘S"
    assert ex.display("alt+f2") == "Alt+F2"

    async def press(key: str, **mods: bool) -> None:
        await drive(w.session, "keydown", key=key, **mods)
        await drive(w.session, "flush")

    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["kbds"]["save"], "Ctrl+S")
        await press("s", ctrl=True)
        await wait_shown(w, c["last"], "ran Save")
        await press("n", ctrl=True, shift=True)
        await wait_shown(w, c["last"], "ran New document")
        assert done == ["save", "new"]
        # an unbound combination runs nothing; Ctrl+F is Find
        await press("x", ctrl=True)
        await press("f", ctrl=True)
        await wait_shown(w, c["last"], "ran Find")
        assert done == ["save", "new", "find"]
        # rebind Save to Ctrl+Shift+S: the old key stops, the new one works
        await enter(w, c["fields"]["save"], "Shift+Mod+S")
        await click(w, c["rebind"]["save"])
        await wait_shown(w, c["status"], "Save is now Ctrl+Shift+S")
        await wait_shown(w, c["kbds"]["save"], "Ctrl+Shift+S")
        assert c["keys"].bindings["save"] == "mod+shift+s"
        await press("s", ctrl=True)
        await press("s", ctrl=True, shift=True)
        await until(lambda: done[-1] == "save" and len(done) == 4, timeout=10)
        # conflicts, the reserved palette key and invalid keys are refused; nothing changes
        before = dict(c["keys"].bindings)
        for combo, why in (
            ("mod+f", "already used by Find"),
            ("ctrl+k", "reserved for the command palette"),
            ("mod+banana", "invalid hotkey"),
            ("mod+", "write 'plus'"),
        ):
            await enter(w, c["fields"]["new"], combo)
            await click(w, c["rebind"]["new"])
            await wait_shown(w, c["status"], why)
            assert (await shown(w, c["status"])).startswith("refused")
            assert c["keys"].bindings == before
        # the palette lists the actions with their shortcuts; picking one runs it
        await press("k", ctrl=True)
        await until(lambda: c["palette"].opened is True, timeout=10)
        await drive(s, "waitSelector", selector='[data-action-id="find"]')
        assert "Ctrl+Shift+S" in await _texts(s, "[data-action-id]")
        await drive(s, "clickSelector", selector='[data-action-id="new"]')
        await until(lambda: done[-1] == "new" and len(done) == 5, timeout=10)
        await until(lambda: c["palette"].opened is False, timeout=10)


async def _texts(s: Any, selector: str) -> str:
    return " ".join(await drive(s, "selector", selector=selector))


# =============================================================== onboarding
async def test_onboarding_resumes_at_step_and_is_skipped_once_done(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("onboarding")
    app_id = f"p06_onboarding_{secrets.token_hex(4)}"

    def fresh() -> tuple[ui.AsyncApplication, dict[str, Any]]:
        app = make_app(sandbox, runtime_bin, "onboarding", app_id=app_id)
        return app, ex.build(app)

    # a damaged stored value is ignored: the flow starts at the beginning
    assert ex.decode({"step": 1, "name": "x", "theme": "dark", "done": False})["step"] == 1
    for bad in (None, {"step": 9, "name": "", "theme": "light", "done": False},
                {"step": 0, "name": 3, "theme": "light", "done": False},
                {"step": 0, "name": "", "theme": "neon", "done": False}):  # fmt: skip
        with pytest.raises(ValueError):
            ex.decode(bad)

    # first run: the stepper starts at step 0; answer the first step and leave
    app, c = fresh()
    async with running(app) as w:
        s = w.session
        await drive(s, "waitExists", id=c["stepper"].id)
        assert c["stepper"].active == 0 and c["back"].disabled == True  # noqa: E712
        await click(w, c["forward"])
        await until(lambda: c["stepper"].active == 1, timeout=10)
        await enter(w, c["name"], "Ada")
        await until(lambda: c["flow"].value["name"] == "Ada", timeout=10)
        await until(lambda: app.settings.get(ex.KEY, {}).get("name") == "Ada", timeout=10)
    # restart: resumes at step 1 with the answer, wizard still shown
    app, c = fresh()
    assert c["stepper"].active == 1 and c["name"].value == "Ada"
    async with running(app) as w:
        s = w.session
        await drive(s, "waitExists", id=c["stepper"].id)
        assert await drive(s, "value", id=c["name"].id) == "Ada"
        await present(w, c["main_view"], False)
        await click(w, c["back"])
        await until(lambda: c["stepper"].active == 0, timeout=10)
        await click(w, c["forward"])
        await click(w, c["forward"])
        await until(lambda: c["stepper"].active == 2, timeout=10)
        await wait_shown(w, c["forward"], "Finish")
        await drive(s, "clickText", selector="label", text="dark")
        await until(lambda: c["flow"].value["theme"] == "dark", timeout=10)
        await click(w, c["forward"])  # finish
        await until(lambda: app.settings.get(ex.KEY, {}).get("done") is True, timeout=10)
        await wait_shown(w, c["hello"], "Hello, Ada (dark theme)")
        await present(w, c["wizard"], False)
    # later runs skip onboarding: main page only
    app, c = fresh()
    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["hello"], "Hello, Ada (dark theme)")
        await present(w, c["wizard"], False)
        # "run again" restarts the flow from the beginning
        await click(w, c["restart"])
        await present(w, c["wizard"], True)
        await until(lambda: c["flow"].value == ex.DEFAULT, timeout=10)
        await until(lambda: app.settings.get(ex.KEY) == ex.DEFAULT, timeout=10)


# ============================================================ scheduled jobs
async def test_scheduled_jobs_no_drift_outcomes_toggle_and_clean_cancel(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("scheduled_jobs")
    cancelled: list[str] = []

    async def tick() -> str:
        await asyncio.sleep(0.05)  # work takes time, the schedule must not move
        return "tick"

    async def flaky() -> None:
        raise RuntimeError("boom")

    async def slow() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append("slow")
            raise

    jobs = [
        ex.Job("tick", 0.2, tick), ex.Job("flaky", 0.2, flaky), ex.Job("slow", 0.3, slow),
    ]  # fmt: skip
    app = make_app(sandbox, runtime_bin, "jobs")
    c = ex.build(app, jobs)
    sched, tick_job, flaky_job, slow_job = c["scheduler"], *jobs
    before = live_tasks()
    async with running(app) as w:
        await sched.start()
        await until(lambda: tick_job.runs >= 6, timeout=20)
        # no drift: every due time is exactly first + n * interval, whatever the run took
        due = tick_job.due_log[:6]
        assert [round(d - due[0], 6) for d in due] == [round(i * 0.2, 6) for i in range(6)]
        assert all(s >= d for d, s in zip(tick_job.due_log, tick_job.started_log, strict=False))
        # a failing action is that job's outcome; the others keep running
        assert flaky_job.last == "failed: RuntimeError" and flaky_job.runs >= 2
        assert tick_job.last == "ok: tick"
        # the page shows the table with outcomes
        await wait_shown(w, c["table"], "failed: RuntimeError")
        await wait_shown(w, c["table"], "ok: tick")
        # disable one job with its switch: it stops, the other keeps going
        runs = tick_job.runs
        flaky_runs = flaky_job.runs
        await click(w, c["switches"]["flaky"])
        await until(lambda: flaky_job.enabled is False, timeout=10)
        await until(lambda: tick_job.runs >= runs + 3, timeout=20)
        stopped_at = flaky_job.runs
        assert stopped_at <= flaky_runs + 1  # at most the run that was already due
        await wait_shown(w, c["table"], "off")
        # enable again: re-anchored one interval from now, then it runs again
        await click(w, c["switches"]["flaky"])
        await until(lambda: flaky_job.enabled is True, timeout=10)
        await until(lambda: flaky_job.runs > stopped_at, timeout=20)
        # a job still running at shutdown is cancelled, and nothing is left behind
        await until(lambda: slow_job.started_log, timeout=20)
        await sched.stop()
        assert cancelled == ["slow"]
        done = tick_job.runs
        await asyncio.sleep(0)  # let anything left over run
        assert tick_job.runs == done
        # no job task or scheduler task is left running (only the app's own tasks remain)
        assert all(j.task is None or j.task.done() for j in jobs)
        await until(lambda: not [t for t in live_tasks() - before if "scheduled_jobs" in repr(t)])


# ========================================================= live config reload
async def test_live_config_reload_keeps_last_good_config_on_errors(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("live_config_reload")
    # validation: every failure is a ValueError with a reason, nothing else escapes
    assert ex.validate('{"title": "T"}') == {**ex.DEFAULTS, "title": "T"}
    for bad, why in (
        ("{", "not valid JSON"),
        ("[1]", "top level"),
        ('{"nope": 1}', "unknown keys: nope"),
        ('{"title": ""}', "title"),
        ('{"refresh_seconds": true}', "refresh_seconds"),
        ('{"refresh_seconds": 9999}', "refresh_seconds"),
        ('{"accent": "pink"}', "accent"),
    ):
        with pytest.raises(ValueError, match=why):
            ex.validate(bad)
    app = make_app(sandbox, runtime_bin, "config reload", ex)
    root = tmp_path / "cfg"
    root.mkdir()
    cfg_file = root / "config.json"
    cfg_file.write_text('{"title": "From disk", "refresh_seconds": 12, "accent": "grape"}')
    c = ex.build(app, root)
    async with running(app) as w:
        await c["config"].start()
        await wait_shown(w, c["title"], "From disk")
        await wait_shown(w, c["details"], "refresh every 12 s, accent grape")
        await present(w, c["alert"], False)
        # an external edit is picked up without a click
        cfg_file.write_text('{"title": "Edited outside", "refresh_seconds": 3}')
        await wait_shown(w, c["title"], "Edited outside")
        await wait_shown(w, c["details"], "refresh every 3 s")
        # an editor that saves by renaming a new file over the old one works as well
        tmp = root / ".config.json.tmp"
        tmp.write_text('{"title": "Renamed in"}')
        tmp.replace(cfg_file)
        await wait_shown(w, c["title"], "Renamed in")
        # a half written file: the error is shown, the last good config stays
        cfg_file.write_text('{"title": "half')
        await alert_shows(w, c["alert"], "not valid JSON")
        assert "keeping the last good config" in await shown(w, c["alert"])
        assert await shown(w, c["title"]) == "Renamed in"
        # valid JSON with invalid values: same
        cfg_file.write_text('{"title": "x", "refresh_seconds": 0}')
        await alert_shows(w, c["alert"], "refresh_seconds must be")
        assert await shown(w, c["title"]) == "Renamed in"
        # fixed: the alert goes away and the new config applies
        cfg_file.write_text('{"title": "Fixed", "accent": "teal"}')
        await wait_shown(w, c["title"], "Fixed")
        await present(w, c["alert"], False)
        # the buttons write through the native filesystem API: broken JSON, then a valid file
        await click(w, c["broken"])
        await alert_shows(w, c["alert"], "not valid JSON")
        assert cfg_file.read_text().startswith('{"title": "half written"')
        assert await shown(w, c["title"]) == "Fixed"
        await click(w, c["valid"])
        await present(w, c["alert"], False)
        assert json.loads(cfg_file.read_text())["accent"] == "teal"
        await until(lambda: c["config"].state.value["title"].startswith("Dashboard "), timeout=10)
        # the file disappearing is an error, not a crash
        shown_title = c["config"].state.value["title"]
        cfg_file.unlink()
        await alert_shows(w, c["alert"], "cannot read config.json")
        assert await shown(w, c["title"]) == shown_title
        await c["config"].stop()


# =================================================================== file drop
async def test_file_drop_paths_are_validated_without_reading_and_dropzone_limits(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("file_drop")
    good = tmp_path / "notes.txt"
    good.write_text("hello")
    huge = tmp_path / "huge.csv"
    with huge.open("wb") as f:
        f.truncate(ex.MAX_BYTES + 1)  # sparse: never read, never allocated
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"MZ")
    folder = tmp_path / "folder.txt"
    folder.mkdir()
    link = tmp_path / "link.txt"
    link.symlink_to(good)
    # the checker alone: every refusal has its reason and nothing is opened
    assert ex.check_path(str(good)) == (good, "")
    assert ex.check_path(str(huge))[1].startswith("too large")
    assert ex.check_path(str(exe))[1] == "type .exe not allowed"
    assert ex.check_path(str(folder))[1] == "not a regular file"
    assert ex.check_path(str(link))[1] == "symbolic link"
    assert ex.check_path(str(tmp_path / "gone.txt"))[1] == "not found"
    assert ex.check_path("relative.txt")[1] == "not a plain absolute path"
    assert (
        ex.check_path(f"{tmp_path}/../{tmp_path.name}/notes.txt")[1] == "not a plain absolute path"
    )
    assert ex.check_path("/tmp/a\0b.txt")[1] == "not a path"
    assert ex.check_path(None)[1] == "not a path"
    app = make_app(sandbox, runtime_bin, "file drop", ex, extra_routes=("events.broadcast",))
    c = ex.build(app)
    async with running(app) as w:
        s = w.session
        c["drops"].start()
        await wait_shown(w, c["native_list"], "nothing dropped")
        # the runtime's filesDropped event carries the paths (no bytes): the same
        # event reaches Python here as when files are dropped from the desktop
        await app.events.broadcast(
            "filesDropped", [str(p) for p in (good, huge, exe, folder, link, tmp_path / "gone.txt")]
        )
        await wait_shown(w, c["native_list"], "accepted notes.txt (5 bytes)")
        listing = await shown(w, c["native_list"])
        for line in (
            "rejected huge.csv: too large",
            "rejected tool.exe: type .exe not allowed",
            "rejected folder.txt: not a regular file",
            "rejected link.txt: symbolic link",
            "rejected gone.txt: not found",
        ):
            assert line in listing, listing
        # a later drop replaces the list; garbage payloads are ignored, not fatal
        await app.events.broadcast("filesDropped", "not a list")
        await wait_shown(w, c["native_list"], "nothing dropped")
        await app.events.broadcast("filesDropped", [str(good)])
        await wait_shown(w, c["native_list"], "accepted notes.txt")
        # in-page drops: accepted types and sizes pass, the rest is refused with the page's codes
        await drive(s, "waitExists", id=c["zone"].id)
        await drive(
            s,
            "ext_drop",
            id=c["zone"].id,
            files=[
                {"name": "a.csv", "type": "text/csv", "text": "x,y"},
                {"name": "evil.exe", "type": "application/x-msdownload", "text": "MZ"},
                {"name": "big.txt", "type": "text/plain", "size": ex.PAGE_MAX_BYTES + 1},
            ],
        )
        await wait_shown(w, c["page_list"], "accepted a.csv (3 bytes)")
        page = await shown(w, c["page_list"])
        assert "rejected evil.exe: file-invalid-type" in page
        assert "rejected big.txt: file-too-large" in page
        c["drops"].stop()
        await app.events.broadcast("filesDropped", [str(exe)])
        await drive(s, "flush")
        assert "tool.exe" not in await shown(w, c["native_list"])


# ============================================================== http from python
async def test_http_from_python_secret_stays_in_python_with_timeout_and_error_shape(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("http_from_python")
    secret = "sk-test-" + secrets.token_hex(8)
    server = ex.QuoteServer(secret).start()
    app = make_app(sandbox, runtime_bin, "http", ex)
    c = ex.build(app, server)
    seen_by_page: list[str] = []
    try:
        async with running(app) as w:
            s = w.session

            async def ask(symbol: str, want: str) -> str:
                await enter(w, c["symbol"], symbol)
                await drive(s, "submit", id=c["form"].id)
                await wait_shown(w, c["result"], want)
                text = await shown(w, c["result"])
                seen_by_page.append(text)
                return text

            # the happy path: the page shows the price, Python sent the secret
            assert await ask("ACME", "ACME costs ") == "ACME costs 128"
            assert server.requests[-1] == {"path": "/quote?symbol=ACME", "authorized": True}
            # upstream error: stable code and status, the body (and its trace) never reaches the page
            text = await ask("FAIL", "UPSTREAM_ERROR")
            assert text == "UPSTREAM_ERROR: the service answered 500"
            assert "trace" not in text and "never show this" not in text
            # timeout: the call returns within the hard limit, not after the 2 s the service takes
            started = time.monotonic()
            assert await ask("SLOW", "UPSTREAM_TIMEOUT") == (
                "UPSTREAM_TIMEOUT: the service did not answer in time"
            )
            assert time.monotonic() - started < 1.9
            # input validation happens before any request is made
            requests = len(server.requests)
            await ask("acme!", "BAD_SYMBOL")
            assert len(server.requests) == requests
            # what a page script gets when it calls the function itself: code, message, details
            r = await drive(s, "sendRaw", method="quote", params={"symbol": "FAIL"})
            assert r["ok"] is False and r["code"] == "UPSTREAM_ERROR"
            ok = await drive(s, "sendRaw", method="quote", params={"symbol": "BETA"})
            assert ok["ok"] is True and set(ok["result"]) == {"symbol", "price"}
            seen_by_page += [json.dumps(r), json.dumps(ok)]
            # the secret never reached the page: not in the DOM, nor in any answer it got
            html = await drive(s, "innerHTML", id=c["form"].id)
            assert secret not in html and all(secret not in t for t in seen_by_page)
            assert secret not in await drive(s, "docTitle")
            # without the secret the service refuses: Python is what holds it
            with pytest.raises(urllib.error.HTTPError) as refused:
                await asyncio.to_thread(urllib.request.urlopen, f"{server.base_url}/quote?symbol=A")
            assert refused.value.code == 401
    finally:
        server.stop()


# ============================================================ error reporting
async def test_error_reporting_both_sources_redaction_and_local_bundle(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("error_reporting")
    # the redaction rules, on their own
    home = str(Path.home())
    msg = ex.redact(
        f"open {home}/notes failed for ada@example.com, Authorization: Bearer abc.def-1 "
        "password=hunter2 token: s3cr3t api_key=K and Bearer zzz.1"
    )
    assert msg.startswith("open ~/notes failed for <email>")
    for leaked in (home, "ada@", "abc.def", "hunter2", "s3cr3t", "=K", "zzz"):
        assert leaked not in msg, msg
    assert "password=<redacted>" in msg and "Authorization: <redacted>" in msg
    assert msg.endswith("and Bearer <redacted>")
    # no network: no networking module is imported and no native network route is used
    tree = ast.parse((PATTERNS / "error_reporting.py").read_text())
    imported = {
        (n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    }
    assert not imported & {"socket", "http", "urllib", "requests", "ssl", "smtplib", "ftplib"}
    assert not [r for r in ex.ROUTES if r.startswith(("net.", "os.exec", "os.spawn"))]

    app = make_app(sandbox, runtime_bin, "errors", ex, asset_roots=[PATTERNS])
    app.add_js_module(PATTERNS / ex.PAGE_MODULE)
    c = ex.build(app)
    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["listing"], "no errors")
        # a Python callback that fails: recorded with its secret and address redacted
        await click(w, c["fail"])
        await wait_shown(w, c["listing"], "[python] RuntimeError: handler failed for <email>")
        assert "password=<redacted>" in await shown(w, c["listing"])
        assert "hunter2" not in await shown(w, c["listing"])
        # errors thrown in the page: an uncaught exception and a rejected promise
        await drive(s, "waitSelector", selector="[data-error-trigger]")
        await drive(s, "clickText", selector="[data-error-trigger]", text="Throw in page")
        await wait_shown(w, c["listing"], "[page] error: ")
        assert "token=<redacted>" in await shown(w, c["listing"])
        await drive(s, "clickText", selector="[data-error-trigger]", text="Reject in page")
        await wait_shown(w, c["listing"], "[page] rejection: page rejection")
        listing = await shown(w, c["listing"])
        assert listing.count("[page]") == 2 and listing.count("[python]") == 1
        # the report is a local file with environment info and both sources
        await click(w, c["send"])
        await wait_shown(w, c["status"], "report written to ")
        path = Path((await shown(w, c["status"])).removeprefix("report written to "))
        assert path.parent == app.paths.location("state") / "reports"
        bundle = json.loads(path.read_text())
        assert {e["source"] for e in bundle["errors"]} == {"python", "page"}
        assert bundle["application"] == {"id": app.app_id}
        assert set(bundle["environment"]) == {"python", "system", "machine", "frozen"}
        text = path.read_text()
        for leaked in (home, "hunter2", "ada@example.com", "abc123"):
            assert leaked not in text
        # bounded: a flood of errors keeps the newest MAX_ERRORS
        for i in range(ex.MAX_ERRORS + 25):
            c["reporter"].add("python", f"flood {i}")
        assert len(c["reporter"].errors) == ex.MAX_ERRORS
        assert c["reporter"].errors[-1]["message"] == f"flood {ex.MAX_ERRORS + 24}"


# ==================================================================== logging
async def test_logging_live_tail_bounded_burst_rotation_and_redaction(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("logging")
    assert ex.logging is std_logging  # the example got the standard module, not itself
    app = make_app(sandbox, runtime_bin, "logging")
    logs = tmp_path / "logs"
    logs.mkdir()
    c = ex.build(app, logs, capacity=100, max_bytes=20_000)
    tail, view, log = c["tail"], c["view"], c["log"]
    async with running(app) as w:
        s = w.session
        # live delivery: a click logs, the line reaches the page
        await drive(s, "clickText", selector="button", text="Info")
        await wait_shown(w, view, "user clicked Info")
        # redaction: the secret is masked in the page and in the file
        await drive(s, "clickText", selector="button", text="Warning with secret")
        await wait_shown(w, view, "password=<redacted> for ada")
        assert "hunter2" not in await shown(w, view)
        for h in log.handlers:
            h.flush()
        on_disk = c["file"].read_text()
        assert "login failed password=<redacted> for ada" in on_disk and "hunter2" not in on_disk
        # the page writes records through the exposed function; bad levels are refused
        ok = await drive(
            s,
            "sendRaw",
            method="log_message",
            params={"level": "ERROR", "message": "from page token=abc"},
        )
        assert ok["ok"] is True
        await wait_shown(w, view, "ERROR   page: from page token=<redacted>")
        bad = await drive(
            s, "sendRaw", method="log_message", params={"level": "LOUD", "message": "x"}
        )
        assert bad["code"] == "INVALID_PARAMS"
        # a burst of 5000 records from a click (a worker thread): bounded and coalesced
        flushes = tail.flushes
        await drive(s, "clickText", selector="button", text="Burst of 5000")
        await wait_shown(w, view, "burst record 4999")
        assert len(tail.lines) == tail.lines.maxlen == 100
        assert tail.dropped >= 5000 - 100
        assert tail.flushes - flushes <= 25, tail.flushes - flushes  # coalesced, not 5000 patches
        page_lines = (await shown(w, view)).splitlines()
        assert len(page_lines) <= 100 and page_lines[-1].endswith("burst record 4999")

        # a heavier burst from several threads at once stays bounded as well
        def spam(n: int) -> None:
            for i in range(n):
                log.info("thread record %d token=zzz", i)

        await asyncio.gather(*(asyncio.to_thread(spam, 3000) for _ in range(4)))
        await until(lambda: "thread record" in tail.lines[-1], timeout=10)
        assert len(tail.lines) == 100
        await wait_shown(w, view, "thread record 2999")
        # the rotating file: size capped, a fixed number of backups, secrets masked
        for h in log.handlers:
            h.flush()
        files = sorted(p.name for p in logs.iterdir())
        assert files == ["app.log", "app.log.1", "app.log.2"], files
        assert all(p.stat().st_size <= 20_000 + 300 for p in logs.iterdir())
        text = "".join(p.read_text() for p in logs.iterdir())
        assert "hunter2" not in text and "token=abc" not in text and "token=zzz" not in text
        # dispose detaches both handlers: later records neither reach the page nor the file
        c["dispose"]()
        before = list(tail.lines)
        log.info("after dispose")
        assert list(tail.lines) == before and not log.handlers


# ================================================================ settings page
async def test_settings_page_validation_apply_persist_and_reset(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("settings_page")
    app_id = f"p06_settings_{secrets.token_hex(4)}"
    # the authoritative check, on its own
    assert ex.validate(ex.defaults()) == {"display_name": "Required"}
    assert ex.validate({**ex.defaults(), "display_name": "Ada", "interval": 61}).keys() == {
        "interval"
    }
    assert ex.validate({**ex.defaults(), "display_name": "A", "language": "xx"}).keys() == {
        "display_name", "language",
    }  # fmt: skip
    with pytest.raises(ValueError):
        ex.decode({"display_name": "A"})

    def fresh() -> tuple[ui.AsyncApplication, dict[str, Any]]:
        app = make_app(sandbox, runtime_bin, "settings", app_id=app_id)
        return app, ex.build(app)

    app, c = fresh()
    async with running(app) as w:
        s = w.session
        name, interval = c["inputs"]["display_name"], c["inputs"]["interval"]
        await wait_shown(w, c["preview"], "Hello stranger: en, autosave every 5 min")

        async def submit() -> None:
            await drive(s, "submit", id=c["form"].id)

        # validation errors: shown at the field, nothing saved
        await enter(w, name, "A")
        await submit()
        await until(lambda: _field_error(s, name, "Must be 2 to 30 characters"), timeout=10)
        assert ex.KEY not in app.settings and app.settings.get(ex.KEY) is None
        await enter(w, name, "Ada")
        await drive(s, "setText", id=interval.id, text="99")
        await drive(s, "keyOn", id=interval.id, key="Enter")
        await until(lambda: interval.value == 99, timeout=10)
        await submit()
        await until(lambda: _field_error(s, interval, "Must be between 1 and 60"), timeout=10)
        assert c["prefs"].value["display_name"] == ""
        # a valid submit is saved and applied
        await drive(s, "setText", id=interval.id, text="10")
        await drive(s, "keyOn", id=interval.id, key="Enter")
        await until(lambda: interval.value == 10, timeout=10)
        await submit()
        await wait_shown(w, c["status"], "saved")
        await wait_shown(w, c["preview"], "Hello Ada: en, autosave every 10 min")
        await until(lambda: app.settings.get(ex.KEY, {}).get("display_name") == "Ada", timeout=10)
        # whatever reaches the save step is validated again in Python (the page is not trusted),
        # whether it comes from a forged submit event or straight from a caller
        r = await drive(
            s, "sendRaw", method="ui_internal.events", params={
                "generation": await drive(s, "generation"),
                "events": [{"eid": "forged", "id": c["form"].id, "name": "submit",
                            "payload": {"values": {"display_name": "x", "interval": 5000}}}],
            },
        )  # fmt: skip
        assert r["ok"] is True
        await wait_shown(w, c["status"], "not saved: no form values")
        c["save_values"]({"display_name": "x", "interval": 5000})
        await wait_shown(w, c["status"], "not saved: display_name: Must be 2 to 30 characters")
        assert c["prefs"].value["display_name"] == "Ada" and c["prefs"].value["interval"] == 10
        # switches and selects apply as they change
        await click(w, c["panel"].input("notify"))
        await wait_shown(w, c["preview"], "notifications on")
        await drive(s, "chooseOption", id=c["panel"].input("language").id, label="de")
        await wait_shown(w, c["preview"], "Hello Ada: de")
        await until(lambda: app.settings.get(ex.KEY, {}).get("notify") is True, timeout=10)
    # persistence: a new run starts from the saved values, in the panel and in the form
    app, c = fresh()
    assert c["prefs"].value["display_name"] == "Ada" and c["prefs"].value["language"] == "de"
    async with running(app) as w:
        s = w.session
        await wait_shown(w, c["preview"], "Hello Ada: de, autosave every 10 min, notifications on")
        assert await drive(s, "value", id=c["inputs"]["display_name"].id) == "Ada"
        assert c["panel"].values == {"autosave": True, "notify": True, "language": "de"}
        # reset: defaults in the state, the panel, the form and the file
        await click(w, c["reset"])
        await wait_shown(
            w, c["preview"], "Hello stranger: en, autosave every 5 min, notifications off"
        )
        assert c["panel"].values == {"autosave": True, "notify": False, "language": "en"}
        await until(
            lambda: _eq(drive(s, "value", id=c["inputs"]["display_name"].id), ""), timeout=10
        )
        await until(lambda: app.settings.get(ex.KEY) == ex.defaults(), timeout=10)


async def _field_error(s: Any, comp: ui.Component, want: str) -> bool:
    return await drive(s, "fieldError", id=comp.id) == want


async def _eq(coro: Any, want: Any) -> bool:
    return await coro == want


# ===================================================================== sqlite
async def test_sqlite_crud_and_bounded_pages_over_100k_rows(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("sqlite")
    app = make_app(sandbox, runtime_bin, "sqlite")
    c = ex.build(app, tmp_path / "items.db")
    store, table = c["store"], c["table"]
    assert store.count() == 100_000 and store.fetched == 0
    # the store alone: capped pages, whitelisted sort, LIKE wildcards escaped, bound parameters
    big = store.page(ui.TableQuery(offset=0, limit=10**9))
    assert len(big.rows) == ex.MAX_PAGE and big.total == 100_000
    hostile = store.page(ui.TableQuery(sort="name); DROP TABLE items;--", search="x' OR '1'='1"))
    assert hostile.total == 0 and store.count() == 100_000
    assert store.count("100%") == 0 and store.count("item 00001") == 10
    store.fetched = 0
    async with running(app) as w:
        s = w.session
        await drive(s, "waitRowKey", id=table.id, key=1)
        assert len(await drive(s, "visibleRowKeys", id=table.id)) == 25
        # paging and sorting fetch one page at a time, never the 100 000 rows
        await drive(s, "clickPage", id=table.id, page=3)
        await drive(s, "waitRowKey", id=table.id, key=51)
        await drive(s, "clickHeader", id=table.id, title="ID")
        await drive(s, "clickHeader", id=table.id, title="ID")
        await drive(s, "waitRowKey", id=table.id, key=100_000)
        assert 0 < store.fetched <= 25 * 12, store.fetched
        # create: a valid row is stored and counted; an empty one never reaches the database
        await drive(s, "clickHeader", id=table.id, title="ID")  # back to a stable order
        await enter(w, c["name"], "Widget")
        await drive(s, "setText", id=c["qty"].id, text="7")
        await drive(s, "keyOn", id=c["qty"].id, key="Enter")
        await until(lambda: c["qty"].value == 7, timeout=10)
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], "added #100001")
        assert store.get(100_001) == {"id": 100_001, "name": "Widget", "qty": 7}
        await wait_shown(w, c["total"], "100,001 rows")
        await enter(w, c["name"], " ")
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], "not added")
        assert store.count() == 100_001
        # update: inline edits are typed and checked; an empty name is refused
        await drive(s, "clickHeader", id=table.id, title="ID")
        await drive(s, "waitRowKey", id=table.id, key=100_001)
        await drive(s, "editCell", id=table.id, key=100_001, col="name", text="Gadget")
        await wait_shown(w, c["status"], "saved #100001 name")
        await drive(s, "editCell", id=table.id, key=100_001, col="qty", text="9")
        await wait_shown(w, c["status"], "saved #100001 qty")
        assert store.get(100_001) == {"id": 100_001, "name": "Gadget", "qty": 9}
        await drive(s, "editCell", id=table.id, key=100_001, col="name", text="  ")
        await wait_shown(w, c["status"], "not saved: the name is empty")
        assert store.get(100_001) is not None and store.get(100_001)["name"] == "Gadget"  # type: ignore[index]
        # delete: cancel keeps the row, confirm removes it
        await drive(s, "clickRowAction", id=table.id, key=100_001, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete Gadget?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="cancel"]')
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", present=False)
        assert store.get(100_001) is not None
        await drive(s, "clickRowAction", id=table.id, key=100_001, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete Gadget?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await wait_shown(w, c["status"], "deleted #100001")
        assert store.get(100_001) is None and store.count() == 100_000
        await wait_shown(w, c["total"], "100,000 rows")
        assert store.fetched <= 25 * 40  # the whole session read a few hundred rows, not 100 000
    store.close()


# ==================================================================== updater
async def test_updater_check_progress_hash_rejection_and_isolated_install(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    from neutralino.bundle import read_bundle_config

    ex = load_example("updater")
    app = ui.AsyncApplication(
        title="updater",
        width=700,
        height=600,
        runtime=runtime_bin,
        env=sandbox.env(),
        **ex.app_options(),
    )
    app.add_js_module(DRIVER)
    server = ex.ReleaseServer(app.native.extension_id).start()
    c = ex.build(app, server, tmp_path / "work")
    target = c["target"]
    # the generated releases are genuine bundles whose packed config the runtime would accept
    (tmp_path / "x.neu").write_bytes(server.bundle)
    assert read_bundle_config(tmp_path / "x.neu")["version"] == ex.NEW_VERSION
    assert read_bundle_config(target)["version"] == ex.RUNNING_VERSION
    try:
        async with running(app) as w:
            await wait_shown(w, c["status"], "not checked yet")
            # nothing to install before a check
            assert isinstance(c["bar"], ui.Progress) and c["install"].disabled == True  # noqa: E712
            await click(w, c["check"])
            await wait_shown(w, c["status"], "version 2.0.0 is available (checked 1x)")
            await until(lambda: c["install"].disabled == False, timeout=10)  # noqa: E712
            # a tampered release (the manifest announces another hash) is rejected after the
            # download: the copy is untouched, no partial file stays, the bar goes back to 0
            await click(w, c["tampered"])
            await until(lambda: server.tampered is True, timeout=10)
            await click(w, c["check"])
            await wait_shown(w, c["status"], "version 2.0.0 is available (checked 2x)")
            await click(w, c["install"])
            await wait_shown(w, c["status"], "rejected:")
            assert "SHA-256" in await shown(w, c["status"])
            assert target.read_bytes() == c["old_bundle"]
            assert sorted(p.name for p in target.parent.iterdir()) == ["app.neu"]
            assert server.downloads == 1 and c["bar"].value == 0
            # the genuine release: progress follows the download, then the copy is replaced
            await click(w, c["tampered"])
            await until(lambda: server.tampered is False, timeout=10)
            await click(w, c["check"])
            await wait_shown(w, c["status"], "version 2.0.0 is available (checked 3x)")
            mark = len(c["progress_log"])
            await click(w, c["install"])
            await wait_shown(w, c["status"], "installed 2.0.0 into app.neu (a copy)")
            seen = c["progress_log"][mark:]
            assert seen[0] == 0 and seen[-1] == 100 and seen == sorted(seen), seen
            assert any(0 < v < 100 for v in seen), seen  # a real, partial progress was shown
            assert c["bar"].value == 100
            assert target.read_bytes() == server.bundle
            assert read_bundle_config(target)["version"] == ex.NEW_VERSION
            assert sorted(p.name for p in target.parent.iterdir()) == ["app.neu"]
            # the same flow through the API; a caller's own hash must agree with the manifest's
            manifest = await app.native.updater.check_for_updates(f"{server.url}/manifest.json")
            assert manifest["version"] == ex.NEW_VERSION
            with pytest.raises(NativeError) as refused:
                await app.native.updater.install(app_path=target, sha256="1" * 64)
            assert refused.value.code == "NE_UP_UPDINER"
            await app.native.updater.install(app_path=target)
            assert target.read_bytes() == server.bundle
    finally:
        server.stop()
