# ADR-020 Code editor dependency: CodeMirror 6

Status: accepted (2026-12-04, P04 planning); verification is P04.05's acceptance.

## Context
Spec 16 requires a real code editor (edit, selection, language, undo/redo, save,
keyboard) from one maintained local dependency when the pinned set has none, and
states that code-highlight is not a code editor. The pinned workspace (ADR-019) has
Tiptap for rich text and `@mantine/code-highlight` for read-only code, but no editor.
Constraints: WebKitGTK 2.54 under the stock runtime, ADR-019 CSP (`script-src 'self'`,
no `unsafe-eval`, `style-src 'unsafe-inline'`), no CDN, offline wheel, React 19 shared
instance, bundle size in the packaged renderer.

## Alternatives
- **Monaco**: needs dedicated web workers (CSP `worker-src`, blob or separate worker
  files), an AMD/ESM loader setup and several MB of assets; its language services expect
  worker scripts. Too heavy and needs a CSP widening.
- **Ace**: older architecture, worker-based syntax checking, global `ace` object; weaker
  React 19 fit.
- **Plain `<textarea>`** with highlighting overlay: no real undo history grouping,
  selection model or language support; would be a fake editor.
- **CodeMirror 6** (MIT, actively maintained, modular ES modules, no workers, no eval,
  styles injected as `<style>` elements, which `style-src 'unsafe-inline'` already allows).

## Decision
Use CodeMirror 6, pinned exactly in the root `package.json`/lock: `@codemirror/state`,
`@codemirror/view`, `@codemirror/commands`, `@codemirror/language`, `@codemirror/search`,
`@codemirror/autocomplete` and a curated language set (`@codemirror/lang-python`,
`lang-javascript`, `lang-json`, `lang-markdown`, `lang-html`, `lang-css`, `lang-sql`,
`lang-yaml`). Languages are loaded as lazy chunks through the renderer's existing
dynamic-import path, so the base renderer stays small.

`ui.CodeEditor` is a value component (debounced sync, Python value wins without echo
loops, like other text inputs) with typed props (`language` enum from the curated set,
`read_only`, `line_numbers`, `tab_size`, `wrap`, `height`), events (`change`, `save`
on Mod-S, `selection_change` with `{anchor, head}`), and commands (`focus`,
`set_selection`, `undo`, `redo`). No arbitrary extension objects cross the protocol.

## Consequences
- New pinned npm dependencies; licences are MIT and must appear in the renderer
  third-party notices (P05.05).
- Undo history is the editor's own; a Python value update replaces the document as one
  transaction (`addToHistory` per the editor's rules) and must keep the caret where
  possible, as for TextInput.
- `ui.MarkdownEditor` may reuse the editor with `language="markdown"` plus a sanitised
  preview (DOMPurify, already pinned).

## Verification (P04.05)
Real-runtime tests in WebKitGTK: typing reaches Python (debounced) and Python updates
reach the page; selection and `selection_change`; undo/redo via keys and commands;
Mod-S `save` event; language switch; read-only; CSP violation listener reports none;
offline wheel launch renders the editor.
