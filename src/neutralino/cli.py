"""``neutralino`` command line.

Exit codes: 0 success; 1 operation failed (including an app run by
``neutralino run`` exiting non-zero; its status is printed); 2 usage error
(argparse); 3 validation error (project, config, archive or other input);
4 environment error (missing runtime, platform, webview, display or tool).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__, runtime
from .development import appspec as _appspec
from .development import doctor as _doctor
from .development import packaging as _packaging
from .development import processes as _processes
from .development import templates as _templates
from .development.files import WriteReport
from .errors import RuntimeIntegrityError, UnsupportedError, ValidationError

__all__ = ["main"]

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_VALIDATION, EXIT_ENVIRONMENT = 0, 1, 2, 3, 4


def _print_report(report: WriteReport, dest: Path) -> int:
    for rel in report.created:
        print(f"created   {dest / rel}")
    for rel in report.overwritten:
        print(f"replaced  {dest / rel}")
    for rel in report.unchanged:
        print(f"unchanged {dest / rel}")
    for rel, diff in report.conflicts.items():
        print(f"conflict  {dest / rel} (exists and differs; use --force to replace)")
        sys.stdout.write(diff if diff.endswith("\n") else diff + "\n")
    return EXIT_VALIDATION if report.conflicts else EXIT_OK


def cmd_init(a: argparse.Namespace) -> int:
    dest = Path(a.path)
    report = _templates.scaffold_template(
        dest,
        a.template,
        name=a.name,
        app_id=a.app_id,
        updates_repo=a.repo if a.updates or "updates" in (a.feature or ()) else None,
        force=a.force,
        features=None if a.feature is None else [f for f in a.feature if f != "none"],
    )
    code = _print_report(report, dest)
    if code == EXIT_OK and a.template != "vanilla":
        print(
            f"\nNext: cd {dest} && uv sync && uv run neutralino runtime install "
            "&& uv run neutralino run"
        )
    elif code == EXIT_OK:
        print(f"\nNext: cd {dest} && neutralino runtime install && neutralino run")
    if code == EXIT_OK:
        print(
            "Offline: neutralino runtime install --archive ZIP --offline (a local copy of the "
            "release zip), or set NEUTRALINO_RUNTIME to a runtime binary you have; "
            "uv sync then needs the packages in the uv cache."
        )
    return code


def _print_plan(plan: Any, as_json: bool, written: list[str] | None) -> None:
    data = plan.as_dict()
    if written is not None:
        data["written"] = written
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return
    for e in data["entries"]:
        print(f"{e['operation']:<10}{plan.root / e['path']} ({e['owner']})")
    for d in data["diagnostics"]:
        print(f"{d['severity']}: {d['path']}: {d['message']}", file=sys.stderr)


def cmd_generate(a: argparse.Namespace) -> int:
    from .development import generator
    from .development.design_project import is_design_project

    root = Path(a.project)
    designer = is_design_project(root)
    if not designer and (a.force or a.detach or a.discard_interrupted):
        print(
            f"error: {root} has no design/ (--force, --detach and --discard-interrupted "
            "apply to designer projects)",
            file=sys.stderr,
        )
        return EXIT_USAGE
    plan = generator.plan_project(root)
    written = None
    if plan.ok and not a.dry_run:
        written = generator.apply_project(plan)
    if not designer:
        _print_plan(plan, a.json, written)
        return EXIT_OK if plan.ok else EXIT_VALIDATION
    design, code = _generate_design(root, a)
    if a.json:
        data = plan.as_dict()
        if written is not None:
            data["written"] = written
        print(json.dumps({**data, "design": design}, indent=2, ensure_ascii=False))
    else:
        _print_plan(plan, False, written)
        _print_design(root, design)
    return code if plan.ok else EXIT_VALIDATION


def _validate_design(root: Path) -> list[Any]:
    """Diagnostics of a designer project's design/ (none for other projects)."""
    from .development import generator
    from .development.design_project import DesignProject, is_design_project
    from .development.project import ProjectError

    if not is_design_project(root):
        return []
    try:
        problems = DesignProject(root).validate()
    except ProjectError as e:
        return [generator.Diagnostic("error", "design", e.message)]
    return [
        generator.Diagnostic(
            p.get("severity", "error"),
            p["path"] if p["path"] != "$" and not p["path"].startswith("$.") else p["file"],
            f"{p['path']}: {p['message']}" if p["path"].startswith("$") else p["message"],
        )
        for p in problems
    ]


def _generate_design(root: Path, a: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """Run the designer part of ``generate``: (report, exit code)."""
    from .development.design import DesignError
    from .development.design_project import DesignProject
    from .development.project import ProjectError

    try:
        dp = DesignProject(root)
        if a.discard_interrupted:
            return {"discarded": dp.project.discard_blocked()}, EXIT_OK
        if a.detach:
            return dp.detach(a.detach), EXIT_OK
        return dp.generate(force=a.force, dry_run=a.dry_run), EXIT_OK
    except DesignError as e:
        return {
            "ok": False,
            "error": {
                "code": e.code,
                "message": str(e),
                "diagnostics": [d.as_dict() for d in e.diagnostics],
            },
        }, EXIT_VALIDATION
    except ProjectError as e:
        return {"ok": False, "error": e.as_dict()}, EXIT_VALIDATION


def _print_design(root: Path, report: dict[str, Any]) -> None:
    for f in report.get("files", []):
        if f["operation"] != "unchanged":
            note = f" - {f['message']}" if f.get("message") else ""
            print(f"{f['operation']:<10}{root / f['path']} ({f['owner']}){note}")
    for key in ("detached", "discarded"):
        for path in report.get(key, []):
            print(f"{key:<10}{path}")
    err = report.get("error")
    if err:
        print(f"error: {err['message']}", file=sys.stderr)
        for c in err.get("details", {}).get("conflicts", []):
            print(f"conflict: {c['path']}: {c.get('message', '')}", file=sys.stderr)
        for d in err.get("diagnostics", []):
            print(f"error: {d['path']}: {d['message']}", file=sys.stderr)
    elif "revision" in report:
        print(f"revision {report['revision']}: {root / 'design'}")


def cmd_validate(a: argparse.Namespace) -> int:
    from .development import generator

    plan = generator.plan_project(Path(a.project))
    stale = [
        e.path for e, op in zip(plan.entries, plan.operations, strict=True) if op != "unchanged"
    ]
    diagnostics = list(plan.diagnostics) + [
        generator.Diagnostic(
            "error",
            path,
            f"out of date with app.toml; run `neutralino generate --project {a.project}`",
        )
        for path in stale
    ]
    diagnostics += _validate_design(plan.root)
    ok = not any(d.severity == "error" for d in diagnostics)
    if a.json:
        print(
            json.dumps(
                {
                    "project": str(plan.root),
                    "ok": ok,
                    "diagnostics": [d.as_dict() for d in diagnostics],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for d in diagnostics:
            print(f"{d.severity}: {d.path}: {d.message}", file=sys.stderr)
        print(f"{'valid' if ok else 'invalid'}: {plan.root}")
    return EXIT_OK if ok else EXIT_VALIDATION


def _check_init_options(p: argparse.ArgumentParser, a: argparse.Namespace) -> None:
    if a.command != "init":
        return
    if a.uv and a.template == "vanilla":
        p.error("--uv needs --template python-ui, hybrid or react")
    if a.feature and a.template == "vanilla":
        p.error("--feature needs --template python-ui, hybrid or react")
    if a.updates and not a.repo:
        p.error("--updates github needs --repo owner/name")
    if a.repo and not a.updates and "updates" not in (a.feature or ()):
        p.error("--repo needs --updates github (or --feature updates)")
    if "updates" in (a.feature or ()) and not a.repo:
        p.error("--feature updates needs --repo owner/name")


def _check_release_options(p: argparse.ArgumentParser, a: argparse.Namespace) -> None:
    if a.command != "release" or a.mode == "managed":
        return
    used = {
        "--requirements": a.requirements,
        "--wheelhouse": a.wheelhouse,
        "--python-version": a.python_version,
        "--wheel-platform": a.wheel_platform,
    }
    if any(used.values()):
        p.error(f"{', '.join(k for k, v in used.items() if v)} need --mode managed")


def _check_build_options(p: argparse.ArgumentParser, a: argparse.Namespace) -> None:
    if a.command != "build":
        return
    managed_only = {
        "--requirements": a.requirements,
        # portable builds take wheels from --wheelhouse only for --abi-payload
        "--wheelhouse": a.wheelhouse and not a.abi_payload,
        "--python-version": a.python_version,
        "--platform": a.platform,
    }
    if a.mode == "portable":
        used = [k for k, v in managed_only.items() if v]
        if used:
            p.error(f"{', '.join(used)} need --mode managed")
        if a.abi_tag and not a.abi_payload:
            p.error("--abi-tag needs --abi-payload")
    else:
        if a.bundle:
            p.error("--bundle is not supported with --mode managed")
        if a.abi_payload or a.abi_tag:
            p.error(
                "--abi-payload/--abi-tag are portable-build options; with --mode managed, "
                "list compiled dependencies in the hashed requirements instead"
            )


def _json_out(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True))


def cmd_components_list(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    rows = _catalog.list_components()
    if a.json:
        _json_out(rows)
        return EXIT_OK
    width = max((len(r["name"]) for r in rows), default=4)
    for r in rows:
        print(f"{r['name']:<{width}}  {r['family']:<12}  {r['description']}")
    return EXIT_OK


def cmd_components_describe(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    contract = _catalog.describe_component(a.name)
    if a.json:
        _json_out(contract)
    else:
        print(_catalog.format_component(contract))
    return EXIT_OK


def _print_entries(entries: list[Any], as_json: bool, empty: str) -> int:
    if as_json:
        _json_out([{"name": e.name, "description": e.description} for e in entries])
    elif not entries:
        print(empty)
    else:
        width = max(len(e.name) for e in entries)
        for e in entries:
            print(f"{e.name:<{width}}  {e.description}")
    return EXIT_OK


def cmd_templates_list(a: argparse.Namespace) -> int:
    from .development.apptemplates import list_templates
    from .development.features import FEATURES

    templates = list_templates()
    features = [f.as_dict() for f in FEATURES.values()]
    if a.json:
        print(json.dumps({"templates": templates, "features": features}, indent=2))
        return EXIT_OK
    for t in templates:
        print(f"{t['id']:<17} {t['kind']:<7} {t['description']}")
    print("\nfeatures (--feature, repeatable):")
    for f in features:
        req = f" (requires {', '.join(f['requires'])})" if f["requires"] else ""
        print(f"  {f['name']:<13} {f['description']}{req}")
    return EXIT_OK


def cmd_examples_list(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    return _print_entries(
        _catalog.list_examples(), a.json, "no examples are installed in this package"
    )


def cmd_examples_export(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    dest = Path(a.dest)
    return _print_report(_catalog.export_example(a.name, dest, force=a.force), dest)


def cmd_skills_list(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    return _print_entries(_catalog.list_skills(), a.json, "no skills are installed in this package")


def cmd_skills_export(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    dest = Path(a.dest)
    return _print_report(_catalog.export_skills(dest, force=a.force, names=a.skill), dest)


def cmd_docs_export(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    dest = Path(a.dest)
    return _print_report(_catalog.export_docs(dest, force=a.force), dest)


def cmd_designer(a: argparse.Namespace) -> int:
    from .designer import app as designer
    from .development.design_project import is_design_project

    if a.project is not None:
        root = Path(a.project).expanduser().resolve()
        if not root.is_dir() or not is_design_project(root):
            print(
                f"error: {root} is not a designer project (no design/project.json); "
                "create one with: neutralino init NAME --template designer",
                file=sys.stderr,
            )
            return EXIT_VALIDATION
    try:
        designer.designer_assets()
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ENVIRONMENT
    return designer.main(a.project, interpreter=a.interpreter)


def cmd_mcp(a: argparse.Namespace) -> int:
    import importlib.util

    from .mcp._service import Policy

    if importlib.util.find_spec("mcp") is None:
        print(
            'error: neutralino mcp needs the MCP SDK: pip install "neutralino-python[mcp]"',
            file=sys.stderr,
        )
        return EXIT_ENVIRONMENT
    from .mcp.server import serve

    serve(
        Policy(
            Path(a.workspace).expanduser(),
            allow_write=a.allow_write,
            allow_exec=a.allow_exec,
            allow_network=a.allow_network,
            interpreter=a.interpreter,
        ),
        skills_extension=a.skills_extension,
    )
    return EXIT_OK


def cmd_adopt(a: argparse.Namespace) -> int:
    from .development.adopt import adopt

    try:
        result = adopt(Path(a.project), dry_run=a.dry_run)
    except ValidationError as e:  # also ProjectError: nothing was written
        print(f"error: {e}", file=sys.stderr)
        return EXIT_VALIDATION
    if a.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_OK
    for page in result["pages"]:
        state = "adopted " if page["adopted"] else "code-managed"
        print(f"{state:12} {page['route']:20} {page['file']}")
        for d in page["diagnostics"]:
            print(f"    {d['file']}:{d['line']}: {d['code']}: {d['message']}")
    for d in result["diagnostics"]:
        print(f"{d['file']}:{d['line']}: {d['code']}: {d['message']}")
    adopted = sum(1 for p in result["pages"] if p["adopted"])
    print(f"{adopted} of {len(result['pages'])} page(s) adopted")
    if a.dry_run:
        print("dry run: nothing was written")
    else:
        for rel in result.get("written", []):
            print(f"wrote {rel}")
    return EXIT_OK


def _signature(fn: dict[str, Any]) -> str:
    """``name(a: int, /, b: str = 'x', *, c: bool = False) -> T`` of a descriptor."""
    parts: list[str] = []
    params = fn["parameters"]
    star = any(p["kind"] == "var_positional" for p in params)
    for i, p in enumerate(params):
        kind = p["kind"]
        if kind == "keyword_only" and not star:
            parts.append("*")
            star = True
        text = {"var_positional": "*", "var_keyword": "**"}.get(kind, "") + p["name"]
        if p.get("type"):
            text += f": {p['type']}"
        if not p.get("required") and kind not in ("var_positional", "var_keyword"):
            text += f" = {p['default']!r}" if p.get("default_known") else " = ..."
        parts.append(text)
        later = params[i + 1]["kind"] if i + 1 < len(params) else None
        if kind == "positional_only" and later != "positional_only":
            parts.append("/")
    out = f"{fn['callable']}({', '.join(parts)})"
    return f"{out} -> {fn['returns']}" if fn.get("returns") else out


def cmd_discover(a: argparse.Namespace) -> int:
    from .development.discovery import discover

    path = Path(a.path).expanduser().resolve()
    cwd = Path.cwd().resolve()
    root = cwd if path.is_relative_to(cwd) else path.parent  # module names from the cwd
    result = discover(root, path.relative_to(root).as_posix())
    failed = any(d["severity"] == "error" for d in result["diagnostics"])
    if a.json:
        _json_out(result)
        return EXIT_VALIDATION if failed else EXIT_OK
    print(f"{result['path']} (module {result['module']})")
    for fn in result["functions"]:
        print(f"  {_signature(fn)}  [{fn['execution']}]")
    for d in result["diagnostics"]:
        print(f"{result['path']}:{d['line']}: {d['severity']} {d['code']}: {d['message']}")
    print(f"{len(result['functions'])} function(s); nothing was imported or run")
    return EXIT_VALIDATION if failed else EXIT_OK


def cmd_quickgui(a: argparse.Namespace) -> int:
    import tomllib

    from .development.quickgui import create

    result = create(Path(a.out), Path(a.file), a.function or None, copy=a.copy)
    root = Path(result["root"])
    how = "copied" if result["copied"] else f"loads {Path(a.file).expanduser().resolve()}"
    print(f"created {root}")
    print(f"module  {result['module']} ({how})")
    print("pages:")
    for route, fn in zip(result["routes"], result["functions"], strict=False):
        print(f"  {route}  {fn}")
    for d in result["diagnostics"]:
        print(f"{result['module']}:{d['line']}: {d['severity']} {d['code']}: {d['message']}")
    meta = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
    script = next(iter(meta.get("project", {}).get("scripts", {})), result["package"])
    print(f"run it: cd {shlex.quote(str(root))} && uv run {script}")
    return EXIT_OK


def cmd_explorer(a: argparse.Namespace) -> int:
    from .development import catalogue as _catalog

    entry = _catalog.explorer_entry()
    status = _processes.run_app([sys.executable, str(entry)], entry.parent)
    if status != 0:
        print(f"error: the Explorer exited with status {status}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def cmd_runtime_install(a: argparse.Namespace) -> int:
    if a.archive is not None and not Path(a.archive).is_file():
        raise ValidationError(f"--archive {a.archive}: no such file")
    try:
        info = runtime.install(a.version, archive=a.archive, offline=a.offline)
    except RuntimeIntegrityError as e:
        if a.archive is not None:  # the given archive is bad input, not the environment
            raise ValidationError(str(e)) from None
        raise
    print(f"installed Neutralino {info.version} for {info.platform}: {info.path}")
    print(f"sha256 {info.sha256} (matches the pinned release lock)")
    return EXIT_OK


def cmd_runtime_path(a: argparse.Namespace) -> int:
    info = runtime.resolve_binary(version=a.version)
    print(info.path)
    if not info.pinned:  # an override: used as given, but never passed off as pinned
        print(
            f"warning: {info.path} ({info.source} override) has sha256 {info.sha256}; "
            f"it is not the pinned Neutralino {info.version} build",
            file=sys.stderr,
        )
    return EXIT_OK


def cmd_doctor(a: argparse.Namespace) -> int:
    result = _doctor.doctor(
        config_path=Path(a.config) if a.config else None,
        smoke=a.smoke,
        project=Path(a.project).resolve(),
    )
    if a.json:
        print(json.dumps(result, indent=2))
    else:
        sdk = result["sdk"]
        print(
            f"neutralino-python {sdk['version']} (runtime {sdk['core']}, client "
            f"{sdk['client']}) on {result['platform']}"
        )
        for c in result["checks"]:
            mark = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}[c["status"]]
            print(f"[{mark}] {c['check']}: {c['detail']}")
            if c["status"] != "ok" and c["fix"]:
                print(f"        fix: {c['fix']}")
    if any(c["check"] in ("config", "icon") and c["status"] == "fail" for c in result["checks"]):
        return EXIT_VALIDATION  # the given --config or the app's icon is invalid input
    return EXIT_OK if result["ok"] else EXIT_ENVIRONMENT


def cmd_run(a: argparse.Namespace) -> int:
    project = Path(a.project).resolve()
    entry = project / a.app
    if not entry.is_file():
        print(f"error: entry point {entry} not found (use --app)", file=sys.stderr)
        return EXIT_VALIDATION
    if a.watch:
        w = _processes.Watcher(project, a.app, frontend=a.frontend, debounce=a.debounce / 1000)
        return w.run()
    status = _processes.run_app([sys.executable, a.app], project)
    if status != 0:
        print(f"error: the app exited with status {status}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def cmd_build(a: argparse.Namespace) -> int:
    if a.mode == "managed":
        from .development import managed as _managed

        managed = _managed.build_managed(
            Path(a.project),
            entry=a.app,
            out=Path(a.out) if a.out else None,
            frontend_dir=a.frontend,
            frontend_cmd=_frontend_argv(a.frontend_cmd),
            vendor=a.vendor,
            requirements=a.requirements,
            wheelhouse=Path(a.wheelhouse) if a.wheelhouse else None,
            python_version=a.python_version,
            platforms=a.platform,
        )
        for note in managed.notes:
            print(f"note: {note}")
        print(f"built {managed.out} ({managed.files} files, {managed.wheels} wheels)")
        print(f"install with: {managed.out / 'install.sh'}")
        return EXIT_OK
    result = _packaging.build(
        Path(a.project),
        entry=a.app or "app.py",
        out=Path(a.out) if a.out else None,
        frontend_dir=a.frontend,
        frontend_cmd=_frontend_argv(a.frontend_cmd),
        bundle=a.bundle,
        offline=a.offline,
        vendor=a.vendor,
        abi_payloads=a.abi_payload,
        abi_tags=a.abi_tag,
        wheelhouse=Path(a.wheelhouse) if a.wheelhouse else None,
    )
    print(f"built {result.out} ({result.files} files)")
    print(f"run with: {result.out / ('run.bat' if os.name == 'nt' else 'run.sh')}")
    return EXIT_OK


def cmd_release(a: argparse.Namespace) -> int:
    from .updates import UpdateError
    from .updates.release import build_release

    try:
        r = _release(a, build_release)
    except UpdateError as e:  # e.g. a --base-url that is not https
        raise ValidationError(str(e)) from None
    for f in r.files:
        print(f"wrote {f} ({f.stat().st_size} bytes)")
    print(f"release {r.manifest.version} ({a.mode}) for {', '.join(r.manifest.assets)}; nothing "
          "was published (upload these files yourself, e.g. gh release create)")  # fmt: skip
    return EXIT_OK


def _release(a: argparse.Namespace, build_release: Any) -> Any:
    return build_release(
        Path(a.project),
        Path(a.out),
        a.platform,
        a.version,
        base_url=a.base_url,
        vendor=a.vendor,
        frontend_dir=a.frontend,
        mode=a.mode,
        requirements=a.requirements,
        wheelhouse=Path(a.wheelhouse) if a.wheelhouse else None,
        python_version=a.python_version,
        platforms=a.wheel_platform,
    )


def _update_manager(a: argparse.Namespace) -> Any:
    from .updates import InstallPaths, UpdateManager, load_config
    from .updates._layout import Layout, LayoutError

    if a.config is not None:
        return UpdateManager(load_config(a.config))
    paths = InstallPaths.for_app(a.app_id)
    try:
        current = Layout(paths.root).read_pointer().current
    except (LayoutError, OSError) as e:
        raise ValidationError(f"{paths.root}: unreadable install pointer ({e})") from None
    if current is None:
        raise ValidationError(f"{a.app_id} is not installed in {paths.root} (no current.json)")
    toml = paths.root / "versions" / current / "app" / "app.toml"
    if not toml.is_file():
        raise ValidationError(f"{toml} is missing: version {current} has no app.toml")
    return UpdateManager(load_config(toml), paths, running_version=current)


def cmd_updates_check(a: argparse.Namespace) -> int:
    from .updates import GhMissingError, UpdateError, UpdateStatus

    manager = _update_manager(a)
    try:
        result = manager.check()
        if a.stage and result.status is UpdateStatus.AVAILABLE:
            result = manager.download_and_stage(result)
    except UpdateError as e:
        if isinstance(e, ValidationError):
            raise
        if a.json:
            _json_out({"status": "error", "error": type(e).__name__, "message": str(e),
                       "hint": e.hint})  # fmt: skip
        else:
            print(f"error: update check failed: {e}", file=sys.stderr)
        return EXIT_ENVIRONMENT if isinstance(e, GhMissingError) else EXIT_FAILED
    if a.json:
        _json_out({"status": result.status.value, "current": result.current_version,
                   "latest": result.latest_version, "message": result.message,
                   "root": str(manager.paths.root)})  # fmt: skip
    else:
        print(result.message)
    return EXIT_OK


def _frontend_argv(words: list[str] | None) -> list[str] | None:
    """``--frontend-cmd`` as argv: one quoted string is split like a shell would
    (no shell runs it); several words are taken as they are."""
    if not words:
        return None
    return shlex.split(words[0]) if len(words) == 1 else list(words)


def _milliseconds(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return value


def cmd_frontend_export(a: argparse.Namespace) -> int:
    dest = Path(a.dest)
    return _print_report(
        _templates.export_frontend(dest, include_client=a.with_client, force=a.force), dest
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="neutralino", description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    p.add_argument(
        "--version",
        action="version",
        version=f"neutralino-python {__version__} (runtime {runtime.CORE_VERSION})",
    )
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser(
        "init", help="create a new app as a uv package (never overwrites without --force)"
    )
    s.add_argument("path", nargs="?", default=".")
    s.add_argument("--name")
    s.add_argument("--force", action="store_true")
    s.add_argument(
        "--template",
        choices=_appspec.TEMPLATES,
        default="python-ui",
        metavar="ID",
        help="python-ui (default): pure Python UI; hybrid: + plain-JS component and CSS; "
        "react: + prebuilt React component; designer: UI generated from design/project.json "
        "(uv packages); vanilla: the HTML/JS frontend scaffold + app.toml; and the working "
        "app templates (blank, dashboard, crud-sqlite, ...): neutralino templates list",
    )
    s.add_argument(
        "--feature",
        action="append",
        choices=(*_appspec.FEATURES, "none"),
        metavar="NAME",
        help="optional parts, repeatable: tests (starter tests, the default), agents, ci, "
        "icons, logging, multi_window, settings, skills, theme, tray, updates (see "
        "neutralino templates list); --feature none for none",
    )
    s.add_argument("--app-id", help="application id for app.toml (default org.example.<name>)")
    s.add_argument(
        "--updates", choices=("github",), help="write an [updates] section (needs --repo)"
    )
    s.add_argument("--repo", metavar="OWNER/NAME", help="GitHub repository for --updates")
    s.add_argument(
        "--uv",
        action="store_true",
        help="accepted for compatibility: python-ui, hybrid and react projects are always "
        "uv packages",
    )
    s.set_defaults(fn=cmd_init)

    tp = sub.add_parser("templates", help="the project templates and features of neutralino init")
    tsub = tp.add_subparsers(dest="templates_command", required=True)
    tl = tsub.add_parser("list", help="every template and feature")
    tl.add_argument("--json", action="store_true")
    tl.set_defaults(fn=cmd_templates_list)

    c = sub.add_parser("components", help="the UI component contracts shipped in this package")
    csub = c.add_subparsers(dest="components_command", required=True)
    cl = csub.add_parser("list", help="every component: name, family, description")
    cl.add_argument("--json", action="store_true")
    cl.set_defaults(fn=cmd_components_list)
    cd = csub.add_parser("describe", help="props, events, slots and examples of one component")
    cd.add_argument("name")
    cd.add_argument("--json", action="store_true")
    cd.set_defaults(fn=cmd_components_describe)

    e = sub.add_parser("examples", help="example apps shipped in this package")
    esub = e.add_subparsers(dest="examples_command", required=True)
    el = esub.add_parser("list")
    el.add_argument("--json", action="store_true")
    el.set_defaults(fn=cmd_examples_list)
    ex = esub.add_parser("export", help="copy one example (never overwrites without --force)")
    ex.add_argument("name")
    ex.add_argument("dest")
    ex.add_argument("--force", action="store_true")
    ex.set_defaults(fn=cmd_examples_export)

    k = sub.add_parser("skills", help="portable agent skills shipped in this package")
    ksub = k.add_subparsers(dest="skills_command", required=True)
    kl = ksub.add_parser("list")
    kl.add_argument("--json", action="store_true")
    kl.set_defaults(fn=cmd_skills_list)
    kx = ksub.add_parser("export", help="copy the skills (never overwrites without --force)")
    kx.add_argument("dest")
    kx.add_argument("--skill", action="append", metavar="NAME", help="only this skill (repeatable)")
    kx.add_argument("--force", action="store_true")
    kx.set_defaults(fn=cmd_skills_export)

    dc = sub.add_parser("docs", help="the offline docs shipped in this package (llms.txt)")
    dsub = dc.add_subparsers(dest="docs_command", required=True)
    dx = dsub.add_parser("export", help="copy the docs (never overwrites without --force)")
    dx.add_argument("dest")
    dx.add_argument("--force", action="store_true")
    dx.set_defaults(fn=cmd_docs_export)

    xp = sub.add_parser("explorer", help="launch the installed component Explorer")
    xp.set_defaults(fn=cmd_explorer)

    dz = sub.add_parser("designer", help="open the visual Designer (on a designer project)")
    dz.add_argument("project", nargs="?", help="a designer project folder to open")
    dz.add_argument(
        "--interpreter",
        choices=("uv", "current"),
        default="uv",
        help="how 'Run app' starts the project: uv run (default) or this Python",
    )
    dz.set_defaults(fn=cmd_designer)

    mc = sub.add_parser(
        "mcp",
        help="serve the SDK's tools, skills and docs to a coding agent over MCP (STDIO)",
        description="Local MCP server on stdin/stdout (needs neutralino-python[mcp]). "
        "Read-only unless started with --allow-write / --allow-exec; a call cannot "
        "grant either. It runs with your rights: the scopes are not a sandbox.",
    )
    mc.add_argument("--workspace", required=True, help="folder that holds the projects")
    mc.add_argument("--stdio", action="store_true", help="STDIO transport (the only one)")
    mc.add_argument(
        "--allow-write", action="store_true", help="create projects, apply designs, edit source"
    )
    mc.add_argument(
        "--allow-exec", action="store_true", help="run, test and build projects as owned jobs"
    )
    mc.add_argument(
        "--allow-network",
        action="store_true",
        help="let jobs' uv resolve and download dependencies (default: UV_OFFLINE=1)",
    )
    mc.add_argument(
        "--skills-extension",
        action="store_true",
        help="also serve the beta io.modelcontextprotocol/skills extension (protocol 2026-07-28)",
    )
    mc.add_argument(
        "--interpreter", choices=("uv", "current"), default="uv", help=argparse.SUPPRESS
    )
    mc.set_defaults(fn=cmd_mcp)

    ad = sub.add_parser(
        "adopt",
        help="read the static UI code of a project into a design (never runs the code)",
    )
    ad.add_argument("--project", default=".", help="the project folder (default: .)")
    ad.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ad.add_argument("--json", action="store_true", help="machine-readable result")
    ad.set_defaults(fn=cmd_adopt)

    dv = sub.add_parser(
        "discover",
        help="list the top-level functions of a Python file (reads it, never runs it)",
    )
    dv.add_argument("path", help="a .py file (module names count from the current folder)")
    dv.add_argument("--json", action="store_true", help="machine-readable result")
    dv.set_defaults(fn=cmd_discover)

    qg = sub.add_parser(
        "quickgui",
        help="make a designer project with a page per function of a Python file",
    )
    qg.add_argument("file", help="the .py file whose functions the pages call")
    qg.add_argument(
        "--function",
        action="append",
        metavar="NAME",
        help="a function to include (repeatable; default: every public top-level function)",
    )
    qg.add_argument("--out", required=True, help="the new project folder (missing or empty)")
    qg.add_argument(
        "--copy",
        action="store_true",
        help="copy the file into the project (default: the project loads it where it is)",
    )
    qg.set_defaults(fn=cmd_quickgui)

    r = sub.add_parser("runtime", help="manage the pinned Neutralino runtime")
    rsub = r.add_subparsers(dest="runtime_command", required=True)
    ri = rsub.add_parser("install", help="download (or take --archive), verify and cache")
    ri.add_argument("--version", default=runtime.CORE_VERSION)
    ri.add_argument("--archive", help="local copy of the official release zip")
    ri.add_argument("--offline", action="store_true", help="never use the network")
    ri.set_defaults(fn=cmd_runtime_install)
    rp = rsub.add_parser("path", help="print the runtime binary path")
    rp.add_argument("--version", default=runtime.CORE_VERSION)
    rp.set_defaults(fn=cmd_runtime_path)

    g = sub.add_parser(
        "generate",
        help="refresh the generated files of a project (the package copy of app.toml)",
    )
    g.add_argument("--project", default=".", help="the project folder (default: .)")
    g.add_argument("--dry-run", action="store_true", help="show the plan, write nothing")
    g.add_argument("--json", action="store_true", help="machine-readable plan")
    g.add_argument(
        "--force",
        action="append",
        default=[],
        metavar="PATH",
        help="designer projects: replace this generated file although it was edited",
    )
    g.add_argument(
        "--detach",
        action="append",
        default=[],
        metavar="PATH",
        help="designer projects: keep this generated file as your own; never regenerate it",
    )
    g.add_argument(
        "--discard-interrupted",
        action="store_true",
        help="designer projects: drop an interrupted change that could not be recovered "
        "because its files changed meanwhile (the files on disk are kept)",
    )
    g.set_defaults(fn=cmd_generate)
    v = sub.add_parser(
        "validate", help="check a project: app.toml, pyproject.toml, generated files"
    )
    v.add_argument("--project", default=".", help="the project folder (default: .)")
    v.add_argument("--json", action="store_true", help="machine-readable diagnostics")
    v.set_defaults(fn=cmd_validate)

    d = sub.add_parser("doctor", help="check runtime, webview, display, tools, config")
    d.add_argument("--json", action="store_true")
    d.add_argument("--config", help="validate this neutralino.config.json")
    d.add_argument(
        "--project",
        default=".",
        help="report the icon of the app in this folder (default: the current folder)",
    )
    d.add_argument(
        "--smoke",
        action="store_true",
        help="start the runtime with a hidden window (window mode, bound to 127.0.0.1) "
        "and make one call",
    )
    d.set_defaults(fn=cmd_doctor)

    run = sub.add_parser("run", help="run the app entry point")
    run.add_argument("--project", default=".")
    run.add_argument("--app", default="app.py", help="entry script (explicit; no module scan)")
    run.add_argument("--frontend", default="frontend")
    run.add_argument("--watch", action="store_true", help="restart/reload on changes")
    run.add_argument("--debounce", type=_milliseconds, default=250, help="milliseconds (>= 0)")
    run.set_defaults(fn=cmd_run)

    b = sub.add_parser(
        "build", help="stage a portable app directory (or, --mode managed, an installer)"
    )
    b.add_argument("--project", default=".")
    b.add_argument(
        "--app",
        default=None,
        help="entry script (default app.py; with --mode managed, [app].entry of app.toml)",
    )
    b.add_argument("--out")
    b.add_argument("--frontend", default="frontend")
    b.add_argument(
        "--frontend-cmd",
        nargs="+",
        metavar="CMD",
        help="command that builds the frontend first, run in the project without a shell: "
        "words up to the next option (--frontend-cmd npm run build --bundle), or one quoted "
        "string, split like a shell, when the command has options of its own "
        "(--frontend-cmd 'npm run build -- --mode production')",
    )
    b.add_argument(
        "--bundle",
        action="store_true",
        help="pack resources.neu with the pinned official neu (needs Node at build time)",
    )
    b.add_argument(
        "--offline",
        action="store_true",
        help="with --bundle: fetch the pinned neu from the npm cache only",
    )
    b.add_argument(
        "--vendor",
        action="append",
        default=[],
        metavar="NAME",
        help="also ship this installed pure-Python distribution and its installed required "
        "dependencies (repeatable; compiled extensions refused). Imports the build cannot "
        "provide fail it",
    )
    b.add_argument(
        "--abi-payload",
        action="append",
        default=[],
        metavar="REQ",
        help="portable: ship this compiled distribution, an exact pin NAME==VERSION, as one "
        "wheel per --abi-tag in vendor-abi/<tag>/ (repeatable; no dependency resolution)",
    )
    b.add_argument(
        "--abi-tag",
        action="append",
        default=[],
        metavar="TAG",
        help="portable, with --abi-payload: target interpreter tag cp3Y-<platform>, e.g. "
        "cp313-win_amd64 (repeatable; default: this interpreter's)",
    )
    b.add_argument(
        "--mode",
        choices=("portable", "managed"),
        default="portable",
        help="portable (default): self-contained directory run with the system Python; "
        "managed: installer that creates an app-specific venv from a bundled wheelhouse",
    )
    b.add_argument(
        "--requirements",
        metavar="FILE",
        help="managed: pinned requirements with --hash lines (default: [package].requirements "
        "of app.toml, else requirements.txt when present)",
    )
    b.add_argument(
        "--wheelhouse",
        metavar="DIR",
        help="managed (or portable with --abi-payload): take the wheels from this directory "
        "(no network) instead of pip download",
    )
    b.add_argument(
        "--python-version",
        metavar="X.Y",
        help="managed: target CPython version (default: this interpreter's)",
    )
    b.add_argument(
        "--platform",
        action="append",
        metavar="TAG",
        help="managed: accepted wheel platform tag (repeatable; default: this machine's "
        "manylinux/linux tags)",
    )
    b.set_defaults(fn=cmd_build)

    rl = sub.add_parser(
        "release", help="build local release assets for neutralino.updates (never publishes)"
    )
    rl.add_argument("--project", default=".")
    rl.add_argument("--out", required=True, help="output folder (outside the project or in dist/)")
    rl.add_argument("--version", help="release version (default: [app] version of app.toml)")
    rl.add_argument("--platform", help="release platform key (default and only: this machine's)")
    rl.add_argument("--base-url", help="absolute https URL the assets will be served from")
    rl.add_argument("--frontend", default="frontend")
    rl.add_argument("--vendor", action="append", default=[], metavar="NAME")
    rl.add_argument(
        "--mode",
        choices=("portable", "managed"),
        default="portable",
        help="managed: ship a wheelhouse; installs and updates build the version's own venv",
    )
    rl.add_argument("--requirements", metavar="FILE", help="managed: as for build")
    rl.add_argument("--wheelhouse", metavar="DIR", help="managed: as for build (no network)")
    rl.add_argument("--python-version", metavar="X.Y", help="managed: as for build")
    rl.add_argument(
        "--wheel-platform", action="append", metavar="TAG", help="managed: build's --platform"
    )
    rl.set_defaults(fn=cmd_release)

    up = sub.add_parser("updates", help="check an installed app or an app.toml for updates")
    usub = up.add_subparsers(dest="updates_command", required=True)
    uc = usub.add_parser("check", help="ask the configured release source (manual check)")
    which = uc.add_mutually_exclusive_group(required=True)
    which.add_argument("--config", metavar="APP_TOML", help="the app.toml of a project")
    which.add_argument("--app-id", help="an installed application (its current version)")
    uc.add_argument(
        "--stage", action="store_true", help="also download, verify and stage a newer version"
    )
    uc.add_argument("--json", action="store_true")
    uc.set_defaults(fn=cmd_updates_check)

    f = sub.add_parser("frontend", help="frontend companion files")
    fsub = f.add_subparsers(dest="frontend_command", required=True)
    fe = fsub.add_parser(
        "export", help="copy python-bridge.mjs and its types (.d.ts, and .d.mts for TypeScript)"
    )
    fe.add_argument("dest", nargs="?", default="frontend")
    fe.add_argument("--with-client", action="store_true", help="also the pinned neutralino.js")
    fe.add_argument("--force", action="store_true")
    fe.set_defaults(fn=cmd_frontend_export)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _check_init_options(parser, args)
    _check_build_options(parser, args)
    _check_release_options(parser, args)
    fn: Any = args.fn
    try:
        return int(fn(args))
    except ValidationError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_VALIDATION
    except (RuntimeIntegrityError, UnsupportedError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ENVIRONMENT
    except subprocess.CalledProcessError as e:
        print(f"error: command failed ({e.returncode}): {e.cmd}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return EXIT_FAILED
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
