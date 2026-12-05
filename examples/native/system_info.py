"""System information (``computer.*``): OS, CPU, memory, kernel, architecture, disks.

Run: uv run python examples/native/system_info.py

"Refresh" reads the static facts once; "Live memory" polls the physical memory
every second and shows the used share in a ring. The machine id, the host name
and the network addresses are not requested, so they cannot end up in a
screenshot or a log. Sizes are shown in GiB.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = [
    "computer.getOSInfo",
    "computer.getCPUInfo",
    "computer.getMemoryInfo",
    "computer.getKernelInfo",
    "computer.getArch",
    "computer.getDisks",
]
GIB = 1024**3
INTERVAL = 1.0


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    task: list[asyncio.Task[None]] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("System information", order=3)
        status = ui.Text("ready")
        info = ui.Code("", block=True)
        live = ui.Switch(label="Live memory", checked=False)
        ring = ui.RingProgress(sections=[{"value": 0, "color": "blue"}], label="memory", size=96)
        used_text = ui.Text("memory: -")

        async def refresh(ev: ui.Event) -> None:
            c = app.native.computer
            try:
                os_info, cpu, kernel, arch = (
                    await c.get_os_info(),
                    await c.get_cpu_info(),
                    await c.get_kernel_info(),
                    await c.get_arch(),
                )
                mem = await c.get_memory_info()
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            # Asked alone: runtime 6.11.0 fails getDisks (NE_RT_NATRTER) on Linux
            # hosts with LVM or zram devices; the other facts still show.
            disks_error: NativeError | None = None
            try:
                disks = await c.get_disks()
            except NativeError as err:
                disks, disks_error = [], err
            lines = [
                f"os: {os_info['name']} {os_info['version']}",
                f"kernel: {kernel['variant']} {kernel['version']}",
                f"arch: {arch}",
                f"cpu: {cpu['model']} ({cpu['physicalCores']} cores, "
                f"{cpu['logicalThreads']} threads)",
                f"memory: {mem['physical']['total'] / GIB:.1f} GiB physical, "
                f"{mem['physical']['available'] / GIB:.1f} GiB available",
            ]
            lines += [
                f"disk {d['mountPoint'] or d['id']}: {d['total'] / GIB:.1f} GiB" for d in disks
            ]
            if disks_error is not None:
                lines.append(f"disks: computer.getDisks failed ({disks_error.code})")
            info.update(text="\n".join(lines))
            if disks_error is not None:
                status.update(text=f"disks unavailable: {disks_error.code}")
            else:
                status.update(text=f"{len(disks)} disks")

        async def poll() -> None:
            while True:
                try:
                    m = (await app.native.computer.get_memory_info())["physical"]
                except NativeError as err:
                    status.update(text=f"failed: {err.code}")
                    return
                used = 100 * (m["total"] - m["available"]) / m["total"] if m["total"] else 0
                ring.update(sections=[{"value": round(used, 1), "color": "blue"}])
                used_text.update(text=f"memory used: {used:.0f} %")
                await asyncio.sleep(INTERVAL)

        async def toggle(ev: ui.ChangeEvent[bool]) -> None:
            if ev.value:
                if not task or task[0].done():
                    task[:] = [asyncio.ensure_future(poll())]
            elif task and not task[0].done():
                task[0].cancel()
                await asyncio.gather(task[0], return_exceptions=True)

        live.on("change", toggle)
        refresh_b = ui.Button("Refresh", on_click=refresh)
    return {
        "status": status, "info": info, "live": live, "ring": ring, "used": used_text,
        "refresh": refresh_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="System information",
        width=560,
        height=520,
        profile="custom",
        native_allow_list=ROUTES,
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
