# Manual GUI checklist

Generated from `reports/manual-checklist.json` by `tools/build_reports.py`. Every item is UNVERIFIED until someone runs it and records the result in the JSON file (`status`, `observed`, `date`, `evidence`).

## MC-PRINT (unverified)

Covers: window.print  
Platforms: linux-x11, linux-wayland, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': window.print
3. In the print dialog choose 'Print to File' (PDF) and save it to a temp folder

Expected: The system print dialog opens over the app window; the call resolves after the dialog closes; the PDF contains the page.

## MC-WM-STATES (unverified)

Covers: window.maximize, window.unmaximize, window.isMaximized, window.minimize, window.unminimize, window.isMinimized, window.setFullScreen, window.exitFullScreen, window.isFullScreen, window.setAlwaysOnTop, window.setBorderless, window.center, window.move  
Platforms: linux-x11, linux-wayland, windows, macos

Steps:

1. On a desktop with a window manager, from the repository root: `uv run python examples/api_explorer/app.py` (no opt-in needed: these entries only need their confirmation box)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call', for each window entry in turn
3. window.maximize, then window.isMaximized (expect true); window.unmaximize; window.minimize, restore from the taskbar, window.isMinimized (expect false); window.setFullScreen, window.isFullScreen (expect true), window.exitFullScreen; window.setAlwaysOnTop with on_top=true, then false; window.setBorderless with borderless=true, then false; window.move to x=100, y=100; window.center

Expected: Each state is visible and the is* getters report it. Under Xvfb (no window manager) the routes run and answer but the states do not change; on Wayland move/center are ignored by the compositor.

## MC-ICON (unverified)

Covers: window.setIcon, window.focus  
Platforms: linux-x11, linux-wayland, windows, macos

Steps:

1. On a desktop with a window manager, from the repository root: `uv run python examples/multi_window/app.py` (opens the main window and a settings window)
2. Put a PNG larger than 1 KiB (e.g. a 64x64 app icon) in `examples/multi_window/frontend/dist/` as `icon.png`; from a Python shell attached to the app, or by adding a temporary `await app.window.set_icon('/icon.png')` after start, set the icon
3. Click into the settings window, then call `await app.window.focus()` on the main window and type a key; then focus the settings window with `secondary.focus()` and type a key

Expected: The taskbar/title bar shows the new icon. Each focus() call raises that window and keyboard input goes to it alone. Under the private Xvfb (no window manager) no _NET_WM_ICON was observed and only the first focus() took X input focus (2026-12-03), so these are manual.

## MC-DIALOGS (unverified)

Covers: os.showOpenDialog, os.showFolderDialog, os.showSaveDialog, os.showMessageBox  
Platforms: linux-kde, linux-gnome, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': os.showOpenDialog, os.showFolderDialog, os.showSaveDialog (leave default_path empty or use a name inside the temp root shown in the header)
3. Pick a file, a folder and a save path in the three dialogs
4. os.showMessageBox with title 'Check', content 'Press Yes', choice YES_NO; press Yes, run it again and press No

Expected: Native dialogs (kdialog on KDE, zenity on GNOME) appear; selections come back as paths; the message box returns YES / NO. Automated tests prove the routes fire the helper through recording stubs and decode its output.

## MC-NOTIFY (unverified)

Covers: os.showNotification  
Platforms: linux-kde, linux-gnome, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': os.showNotification with title 'Hello', content 'From the explorer', icon INFO

Expected: A desktop notification appears. Automated tests prove the helper is invoked with the title and body.

## MC-TRAY (unverified)

Covers: os.setTray  
Platforms: linux-kde, linux-gnome+appindicator, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': os.setTray with menu_items [{"id": "one", "text": "One"}, {"id": "two", "text": "Two"}] (leave icon empty or give a .png path inside the temp root)
3. Click 'One' in the panel's tray menu and watch the Event monitor

Expected: Tray icon visible; clicking an item emits trayMenuItemClicked with its id. Automated runs (no session bus) only prove the route answers.

## MC-OPEN (unverified)

Covers: os.open  
Platforms: linux, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': os.open with url https://neutralino.js.org

Expected: The default browser opens the URL. Automated tests prove xdg-open is invoked with the URL (stub).

## MC-TRASH-HOME (unverified)

Covers: os.trashItem  
Platforms: linux, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': filesystem.writeFile with path trash-test.txt and data 'trash me' (the path is relative to the temp root shown in the header; the explorer refuses paths outside it, so ~/... cannot be used)
3. os.trashItem with path trash-test.txt
4. Open the desktop trash in the file manager, check trash-test.txt is there with its original location `<temp root>/trash-test.txt`, and restore it before closing the explorer (the temp root is deleted at shutdown)
5. Back in the explorer: filesystem.readFile with path trash-test.txt returns 'trash me'

Expected: The file shows up in the user's desktop trash with its original location inside the explorer temp root and can be restored. Automated tests prove the freedesktop trash layout inside a sandbox XDG_DATA_HOME.

## MC-DRAG (unverified)

Covers: window.beginDrag, window.setDraggableRegion, window.unsetDraggableRegion  
Platforms: linux-x11, linux-wayland, windows, macos

Steps:

1. No example has a draggable region, so scaffold one: `uv run neutralino init <tmp>/mc-drag`
2. In `<tmp>/mc-drag/neutralino.config.json` add `"borderless": true` to `modes.window` (its nativeAllowList already allows window.*)
3. In `<tmp>/mc-drag/frontend/index.html` add, as the first child of `<main>`: `<div id="drag-strip">Drag here <button id="drag-keep" type="button">Release region</button></div>`
4. In `<tmp>/mc-drag/frontend/app.js`, right after `Neutralino.init();`, add: `Neutralino.window.setDraggableRegion('drag-strip', { exclude: ['drag-keep'] }); document.getElementById('drag-keep').addEventListener('click', () => Neutralino.window.unsetDraggableRegion('drag-strip'));`
5. From the repository root: `uv run python <tmp>/mc-drag/app.py`
6. Drag the window by the 'Drag here' strip; click 'Release region'; try to drag the strip again

Expected: The borderless window follows the pointer while the strip is dragged; the excluded button stays clickable and does not start a drag; after 'Release region' (unsetDraggableRegion) dragging the strip no longer moves the window.

## MC-DROP (unverified)

Covers: filesDropped  
Platforms: linux, windows, macos

Steps:

1. The explorer takes config only through `create_app(config=...)`. From the repository root run: `uv run python -c "import asyncio, runpy; m = runpy.run_path('examples/api_explorer/app.py'); asyncio.run(m['create_app'](config={'modes': {'window': {'emitDropEvents': True}}}).run())"`
2. Drag two files from the desktop file manager onto the explorer window

Expected: filesDropped appears in the Event monitor (source native) with both paths.

## MC-MENU-MACOS (unverified)

Covers: window.setMainMenu  
Platforms: macos

Steps:

1. On macOS, from the repository root: `uv run python examples/api_explorer/app.py` (no opt-in needed: these entries only need their confirmation box)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': window.setMainMenu with menu [{"id": "file", "text": "File", "menuItems": [{"id": "hello", "text": "Hello"}]}]
3. Click File > Hello in the menu bar and watch the Event monitor

Expected: The menu bar shows the items; mainMenuItemClicked arrives with id hello. Linux is covered by MC-MENU-LINUX.

## MC-MENU-LINUX (unverified)

Covers: window.setMainMenu  
Platforms: linux-x11, linux-wayland

Steps:

1. On a Linux desktop, from the repository root: `uv run python examples/api_explorer/app.py` (no opt-in needed: window.setMainMenu only needs its confirmation box)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': window.setMainMenu with menu [{"id": "file", "text": "File", "menuItems": [{"id": "hello", "text": "Hello"}]}]
3. Click File > Hello in the GTK menu bar and watch the Event monitor

Expected: A GTK menu bar with File > Hello appears above the page (upstream v6.11.0 inserts it on Linux, window.cpp setMainMenu); clicking Hello emits mainMenuItemClicked with id hello in the Event monitor.

## MC-INPUT-LIVE (unverified)

Covers: computer.setMousePosition, computer.sendKey, computer.setMouseGrabbing  
Platforms: linux-x11, windows, macos

Steps:

1. Only in an isolated VM: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (input simulation is refused without it)
2. In the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': computer.setMousePosition with x=100, y=100
3. Select computer.sendKey, type 38 into `key`, tick the confirmation box, click into the empty `state` field and press Enter: that submits the form and leaves the cursor in `state`

Expected: The pointer moves to (100,100); the key's character appears in the `state` field (on X11, keycode 38 is 'a' with a US layout). Verified automatically inside the private Xvfb display; under Wayland sendKey/setMousePosition return errors by design.

## MC-CLIPBOARD-LIVE (unverified)

Covers: clipboard.writeText, clipboard.readText, clipboard.writeImage, clipboard.readImage, clipboard.writeHTML, clipboard.readHTML, clipboard.clear, clipboard.getFormat  
Platforms: linux-x11, linux-wayland, windows, macos

Steps:

1. From the repository root: `EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py` (desktop entries are refused with EXPLORER_DESKTOP_BLOCKED without it); clipboard writes are desktop entries, reads only need confirmation
2. Copy an image in an image viewer, then in the explorer, type the entry id into 'Filter entries' and select it; tick 'I confirm this call may change state' before 'Run through explorer_call': clipboard.getFormat (expect image), clipboard.readImage with format rgba
3. clipboard.writeText with data 'neutralino clipboard check', paste into a text editor
4. clipboard.writeHTML with data `<b>bold</b>`, clipboard.readHTML; clipboard.clear, clipboard.getFormat

Expected: Image dimensions and pixels match; pasted text matches. Automated tests cover the same routes inside the private Xvfb clipboard.
