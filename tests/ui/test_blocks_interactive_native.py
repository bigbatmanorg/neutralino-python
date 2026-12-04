"""Real-runtime behaviour of the interaction blocks (P04.07, WebKitGTK).

``ui.blocks.CardCarousel`` (both variants: card buttons, carousel controls,
quantity/option controls), ``ui.blocks.SortableList`` (real pointer drag in
the list and table variants, Python move) and ``ui.blocks.UploadPanel``
(real File objects dropped through a DataTransfer, validation, content,
table/progress, "Select files" button, native-dialog paths). Block events are
typed and dispatched by Python only; a page cannot send them.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import drive, until
from tests.ui.test_extensions_native import (
    PNG,
    clean,
    make_app,
    mount,
    pointer_drag,
    settle,
)

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def cards(img: str) -> list[dict[str, str]]:
    return [
        {"key": "a", "title": "Alpha", "description": "First", "category": "ONE"},
        {"key": "b", "title": "Beta", "description": "Second", "action_label": "Pick beta"},
        {"key": "c", "title": "Gamma", "image": img},
    ]


async def text_of(s: WindowSession, selector: str) -> list[str]:
    return await drive(s, "ext_text", selector=selector)


# ------------------------------------------------------------- CardCarousel
async def test_card_carousel_variants(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    # the image lives outside the test's directory: trusted explicitly (P05.01)
    app = make_app(sandbox, runtime_bin, "blocks card carousel", asset_roots=[tmp_path])
    (tmp_path / "c.png").write_bytes(PNG)
    img = app.add_asset(tmp_path / "c.png", "cards/c.png")
    actions: list[ui.blocks.CardActionEvent] = []
    slides: list[int] = []
    product: list[ui.blocks.CardActionEvent] = []
    with app.page("/"), ui.Stack():
        cc = ui.blocks.CardCarousel(
            cards(img),
            on_action=actions.append,
            on_slide_change=lambda e: slides.append(e.payload["value"]),
        )
        prod = ui.blocks.CardCarousel(
            cards(img),
            variant="card",
            title="Camera",
            price="$120",
            description="A compact camera",
            options=["Black", "Silver"],
            action_label="Add to cart",
            on_action=product.append,
        )
    s = await mount(app)
    try:
        cid = cc.id
        await until(lambda: drive(s, "ext_count", selector=f'[data-ui-id="{cid}"] button'))
        texts = " ".join(await text_of(s, f'[data-ui-id="{cid}"]'))
        assert "ONE" in texts and "Alpha" in texts and "Pick beta" in texts

        # a card's own button reports that card (typed event)
        await drive(s, "click", id=cc.buttons["b"].id)
        await until(lambda: actions)
        a = actions[-1]
        assert isinstance(a, ui.blocks.CardActionEvent)
        assert (a.key, a.index, a.quantity, a.option) == ("b", 1, None, None)

        # the carousel's next control moves the slide; the block re-reports it
        await drive(
            s,
            "ext_click",
            selector=f'[data-ui-id="{cc.carousel.id}"] .mantine-Carousel-control',
            index=1,
        )
        await until(lambda: slides == [1])
        assert cc.slide == 1

        # product card: page quantity input, Python option, action for the shown image
        assert prod.quantity is not None and prod.option is not None
        await drive(s, "focus", id=prod.quantity.id)
        await drive(s, "setCaret", id=prod.quantity.id, pos=1)
        await drive(s, "type", id=prod.quantity.id, text="3")
        await drive(s, "blur", id=prod.quantity.id)
        await until(lambda: prod.quantity is not None and prod.quantity.value == 13)
        prod.option.value = "Silver"
        prod.slide = 2
        await settle(s)
        await drive(s, "click", id=prod.buttons[""].id)
        await until(lambda: product)
        p = product[-1]
        assert (p.key, p.index, p.quantity, p.option) == ("c", 2, 13, "Silver")
        ptext = " ".join(await text_of(s, f'[data-ui-id="{prod.id}"]'))
        assert "Camera" in ptext and "$120" in ptext and "Add to cart" in ptext

        # block events cannot come from the page
        await drive(s, "ext_emit", id=cid, name="action", payload={"value": "a"})
        await settle(s)
        assert len(actions) == 1
        await clean(s)
    finally:
        await app.shutdown()


# ------------------------------------------------------------- SortableList
async def test_sortable_list_list_and_table(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    title = "blocks sortable"
    app = make_app(sandbox, runtime_bin, title)
    got: list[ui.ReorderEvent] = []
    tgot: list[ui.ReorderEvent] = []
    with app.page("/"), ui.Stack():
        lst = ui.blocks.SortableList(
            [{"key": k, "label": k.upper()} for k in ("x", "y", "z")],
            title="Chores",
            on_reorder=got.append,
        )
        tbl = ui.blocks.SortableList(
            [
                {"key": "r1", "label": "Row 1", "cells": ["Row 1", "10"]},
                {"key": "r2", "label": "Row 2", "cells": ["Row 2", "20"]},
                {"key": "r3", "label": "Row 3", "cells": ["Row 3", "30"]},
            ],
            variant="table",
            columns=["Name", "Value"],
            title="Hidden table title",
            on_reorder=tgot.append,
        )
    s = await mount(app)
    try:
        lid, tid = lst.list.id, tbl.list.id
        await until(lambda: drive(s, "ext_dndOrder", id=lid), timeout=15)
        await until(lambda: drive(s, "ext_dndOrder", id=tid), timeout=15)

        # list variant: drag the whole row (real pointer), x below z
        start = await drive(s, "ext_center", selector=f'[data-ui-id="{lid}"] [data-dnd-key="x"]')
        end = await drive(s, "ext_center", selector=f'[data-ui-id="{lid}"] [data-dnd-key="z"]')
        await pointer_drag(
            s, sandbox, title, [start[0] + 60, start[1]], [start[0] + 60, end[1] + 8]
        )
        await until(lambda: got, timeout=10)
        e = got[-1]
        assert e.sender is lst and isinstance(e, ui.ReorderEvent)
        assert e.order == ["y", "z", "x"] and (e.key, e.from_index, e.to_index) == ("x", 0, 2)
        assert lst.keys == ["y", "z", "x"]

        # table variant: header columns, hidden accessible title, drag by the handle
        heads = await text_of(s, f'[data-ui-id="{tid}"] th')
        assert heads[1:] == ["Name", "Value"] and heads[0] == "Drag handle"
        assert "Hidden table title" in " ".join(await text_of(s, f'[data-ui-id="{tbl.id}"]'))
        start = await drive(
            s, "ext_center", selector=f'[data-ui-id="{tid}"] [data-dnd-handle="r3"]'
        )
        end = await drive(s, "ext_center", selector=f'[data-ui-id="{tid}"] [data-dnd-key="r1"]')
        await pointer_drag(s, sandbox, title, start, [start[0], end[1] - 8])
        await until(lambda: tgot, timeout=10)
        assert tbl.keys == ["r3", "r1", "r2"]
        assert (tgot[-1].key, tgot[-1].from_index, tgot[-1].to_index) == ("r3", 2, 0)

        # Python move reaches the page
        tbl.move("r3", 2)
        for _ in range(100):
            if await drive(s, "ext_dndOrder", id=tid) == ["r1", "r2", "r3"]:
                break
            await asyncio.sleep(0.05)
        assert await drive(s, "ext_dndOrder", id=tid) == ["r1", "r2", "r3"]

        # block events cannot come from the page
        await drive(s, "ext_emit", id=lst.id, name="reorder", payload={"value": ["x", "y", "z"]})
        await settle(s)
        assert len(got) == 1 and len(tgot) == 1
        await clean(s)
    finally:
        await app.shutdown()


# -------------------------------------------------------------- UploadPanel
async def test_upload_panel_drop_button_and_paths(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "blocks upload")
    ups: list[ui.blocks.UploadEvent] = []
    with app.page("/"), ui.Stack():
        panel = ui.blocks.UploadPanel(
            accept=[".csv", "image/png"],
            max_size=600_000,
            max_files=3,
            max_total=1_000_000,
            on_upload=ups.append,
        )
    s = await mount(app)
    try:
        dz = panel.dropzone.id
        await until(lambda: drive(s, "ext_count", selector=f'[data-ui-id="{dz}"]'), timeout=15)
        info = " ".join(await text_of(s, f'[data-ui-id="{panel.id}"]'))
        assert "Upload files" in info and ".csv, image/png" in info and "Select files" in info

        # real files dropped: accepted ones arrive with content, the rest are listed
        await drive(
            s,
            "ext_drop",
            id=dz,
            files=[
                {"name": "data.csv", "type": "text/csv", "text": "a,b\n1,2\n"},
                {"name": "img.png", "type": "image/png", "size": 500_000, "byte": 9},
                {"name": "evil.exe", "type": "application/x-msdownload", "text": "MZ"},
                {"name": "huge.png", "type": "image/png", "size": 700_000},
            ],
        )
        await until(lambda: ups, timeout=20)
        u = ups[-1]
        assert isinstance(u, ui.blocks.UploadEvent) and u.sender is panel
        assert [(f.name, f.size, f.mime, f.path) for f in u.files] == [
            ("data.csv", 8, "text/csv", None),
            ("img.png", 500_000, "image/png", None),
        ]
        assert u.files[0].content == b"a,b\n1,2\n" and u.files[1].content == bytes([9]) * 500_000
        assert dict(u.rejected) == {
            "evil.exe": ("file-invalid-type",),
            "huge.png": ("file-too-large",),
        }
        rows = await text_of(s, f'[data-ui-id="{panel.table.id}"] tbody tr')
        assert len(rows) == 4
        assert any("data.csv" in r and "received" in r for r in rows)
        assert any("huge.png" in r and "rejected: file-too-large" in r for r in rows)
        assert panel.progress.value == 100

        # the batch total is bounded: 2 x 500 KB > 1 MB, the second is refused
        await drive(
            s,
            "ext_drop",
            id=dz,
            files=[
                {"name": f"p{i}.png", "type": "image/png", "size": 500_001, "byte": 1}
                for i in range(2)
            ],
        )
        await until(lambda: len(ups) == 2, timeout=20)
        assert [f.name for f in ups[-1].files] == ["p0.png"]
        assert ups[-1].rejected == [("p1.png", ("total-too-large",))]

        # hostile names are refused in Python (never used as paths)
        await drive(
            s,
            "ext_drop",
            id=dz,
            files=[{"name": "..\\..\\x.csv", "type": "text/csv", "text": "x"}],
        )
        await until(lambda: len(ups) == 3)
        assert not ups[-1].files and ups[-1].rejected[0][1] == ("invalid-name",)

        # the "Select files" button opens the page's file chooser
        await drive(s, "ext_trapFileInput")
        await drive(s, "click", id=panel.button.id)
        await until(lambda: drive(s, "ext_fileClicks"), timeout=5)

        # native-dialog paths: same checks; symlinks and oversize refused
        good = tmp_path / "ok.csv"
        good.write_text("1,2\n")
        big = tmp_path / "big.png"
        big.write_bytes(b"\0" * 600_001)
        wrong = tmp_path / "notes.txt"
        wrong.write_text("x")
        link = tmp_path / "link.csv"
        os.symlink(good, link)
        done = panel.add_paths([good, big, wrong, link])
        assert [(f.name, f.content, f.path) for f in done] == [("ok.csv", b"1,2\n", str(good))]
        await until(lambda: len(ups) == 4)
        assert ups[-1].rejected == [
            ("link.csv", ("too-many-files",)),  # max_files=3: the 4th is refused
            ("big.png", ("file-too-large",)),
            ("notes.txt", ("file-invalid-type",)),
        ]
        assert panel.add_paths([link, tmp_path / "missing.csv"]) == []
        await until(lambda: len(ups) == 5)
        assert ups[-1].rejected == [
            ("link.csv", ("not-a-regular-file",)),
            ("missing.csv", ("not-found",)),
        ]
        rows = await text_of(s, f'[data-ui-id="{panel.table.id}"] tbody tr')
        assert any("ok.csv" in r and "received" in r for r in rows)

        # block events cannot come from the page
        await drive(s, "ext_emit", id=panel.id, name="upload", payload={"value": {}})
        await settle(s)
        assert len(ups) == 5
        panel.clear_files()
        assert panel.received == [] and panel.table.visible is False
        await clean(s)
    finally:
        await app.shutdown()
