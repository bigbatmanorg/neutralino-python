// Workbench side panels and dialogs: pages and windows, assets, fragments,
// the draft-restore and external-change dialogs, and the adopt wizard.
import { useState } from 'react';
import { Badge, Button, Group, Modal, NumberInput, ScrollArea, Select, Stack, Text, TextInput } from '@mantine/core';
import type { Controller } from './controller.ts';
import { ID_RE } from './doc.ts';
import type { DesignAsset, DesignWindow } from './types.ts';

// ------------------------------------------------------------------ pages and windows
function WindowRow({ ctl, w }: { ctl: Controller; w: DesignWindow }) {
  const [title, setTitle] = useState(w.title ?? '');
  const [width, setWidth] = useState<number | string>(w.width ?? '');
  const [height, setHeight] = useState<number | string>(w.height ?? '');
  const commit = () => {
    const next: DesignWindow = { ...w, title };
    if (typeof width === 'number') next.width = width;
    else delete next.width;
    if (typeof height === 'number') next.height = height;
    else delete next.height;
    if (JSON.stringify(next) !== JSON.stringify(w)) void ctl.setWindow(next);
  };
  return (
    <div className="dz-prop" data-testid={`window-${w.id}`}>
      <Text size="xs" fw={600}>Window {w.id} · pages {(w.pages ?? []).join(', ')}</Text>
      <Group gap={4} wrap="nowrap">
        <TextInput size="xs" label="title" data-testid={`window-title-${w.id}`} value={title} onChange={(e) => setTitle(e.currentTarget.value)} onBlur={commit} />
        <NumberInput size="xs" label="width" w={80} min={100} value={width} onChange={setWidth} onBlur={commit} />
        <NumberInput size="xs" label="height" w={80} min={100} value={height} onChange={setHeight} onBlur={commit} />
      </Group>
    </div>
  );
}

export function PagesPanel({ ctl }: { ctl: Controller }) {
  const doc = ctl.sync.view;
  const [id, setId] = useState('');
  const [route, setRoute] = useState('/');
  const [title, setTitle] = useState('');
  const page = ctl.page;
  if (!doc) return <div className="dz-pane" data-testid="pages-panel"><Text size="xs" c="dimmed">No project.</Text></div>;
  const idOk = ID_RE.test(id) && !doc.pages.some((p) => p.id === id);
  return (
    <div className="dz-pane" data-testid="pages-panel">
      <ScrollArea className="dz-scroll">
        <Text size="xs" fw={600}>Pages</Text>
        {doc.pages.map((p) => (
          <Group key={p.id} gap={4} wrap="nowrap" justify="space-between" data-testid={`page-row-${p.id}`}>
            <button type="button" className={`dz-link${p.id === ctl.pageId ? ' is-current' : ''}`} onClick={() => ctl.setPage(p.id)}>
              {p.title || p.id} <code>{p.route}</code>
            </button>
            {doc.pages.length > 1 && (
              <button type="button" className="dz-cell-x" data-testid={`page-remove-${p.id}`} title="Remove page" onClick={() => void ctl.removePage(p.id)}>
                ×
              </button>
            )}
          </Group>
        ))}
        {page && (
          <Group gap={4} mt={4} wrap="nowrap" key={`${page.id}:${page.title}:${page.route}`}>
            <TextInput
              size="xs"
              label="title"
              data-testid="page-title"
              defaultValue={page.title ?? ''}
              onBlur={(e) => e.currentTarget.value !== (page.title ?? '') && void ctl.updatePage(page.id, { title: e.currentTarget.value })}
            />
            <TextInput
              size="xs"
              label="route"
              data-testid="page-route"
              defaultValue={page.route ?? '/'}
              onBlur={(e) => e.currentTarget.value !== page.route && void ctl.updatePage(page.id, { route: e.currentTarget.value })}
            />
          </Group>
        )}
        <Text size="xs" fw={600} mt="sm">New page</Text>
        <Group gap={4} wrap="nowrap" align="flex-end">
          <TextInput size="xs" label="id" data-testid="page-new-id" value={id} onChange={(e) => setId(e.currentTarget.value)} error={id && !idOk ? 'letters, digits, _ -; unused' : undefined} />
          <TextInput size="xs" label="route" data-testid="page-new-route" value={route} onChange={(e) => setRoute(e.currentTarget.value)} />
          <TextInput size="xs" label="title" data-testid="page-new-title" value={title} onChange={(e) => setTitle(e.currentTarget.value)} />
          <Button
            size="xs"
            data-testid="btn-add-page"
            disabled={!idOk || !route.startsWith('/')}
            onClick={() => void ctl.addPage(id, route, title || id).then((o) => o === 'ok' && (setId(''), setRoute('/'), setTitle('')))}
          >
            Add
          </Button>
        </Group>
        <Text size="xs" fw={600} mt="sm">Windows</Text>
        {(doc.windows ?? []).map((w) => (
          <WindowRow key={`${w.id}:${JSON.stringify(w)}`} ctl={ctl} w={w} />
        ))}
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ assets
export function AssetsPanel({ ctl }: { ctl: Controller }) {
  const assets = ctl.sync.view?.assets ?? [];
  const [a, setA] = useState<DesignAsset>({ id: '', path: '', kind: 'image' });
  const ok = ID_RE.test(a.id) && a.path.trim() !== '' && !a.path.startsWith('/') && !a.path.split('/').includes('..');
  return (
    <div className="dz-pane" data-testid="assets-panel">
      <ScrollArea className="dz-scroll">
        <Text size="xs" c="dimmed">Files of the application package, referenced from props as <code>asset:&lt;id&gt;</code>. Python checks each path (inside the package, exists, no symlink).</Text>
        {assets.map((x) => (
          <Group key={x.id} gap={4} wrap="nowrap" justify="space-between" data-testid={`asset-row-${x.id}`}>
            <Text size="xs">
              <code>{x.id}</code> {x.path} <Badge size="xs" variant="light">{x.kind}</Badge>
            </Text>
            <button type="button" className="dz-cell-x" data-testid={`asset-remove-${x.id}`} title="Remove asset" onClick={() => void ctl.removeAsset(x.id)}>
              ×
            </button>
          </Group>
        ))}
        {!assets.length && <Text size="xs" c="dimmed" mt={4}>No assets.</Text>}
        <Group gap={4} mt="sm" align="flex-end" wrap="nowrap">
          <TextInput size="xs" label="id" data-testid="asset-new-id" value={a.id} onChange={(e) => setA({ ...a, id: e.currentTarget.value })} />
          <TextInput size="xs" label="path" data-testid="asset-new-path" placeholder="assets/logo.png" value={a.path} onChange={(e) => setA({ ...a, path: e.currentTarget.value })} />
          <Select
            size="xs"
            label="kind"
            w={80}
            data={['image', 'icon', 'font', 'file']}
            value={a.kind}
            onChange={(v) => v && setA({ ...a, kind: v as DesignAsset['kind'] })}
            comboboxProps={{ withinPortal: true }}
          />
          <Button size="xs" data-testid="btn-add-asset" disabled={!ok} onClick={() => void ctl.setAsset({ ...a, path: a.path.trim() }).then((o) => o === 'ok' && setA({ id: '', path: '', kind: a.kind }))}>
            Add
          </Button>
        </Group>
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ fragments
const FRAGMENT_RE = /^[a-z][a-z0-9_-]{0,63}$/;

export function FragmentsPanel({ ctl }: { ctl: Controller }) {
  const [name, setName] = useState('');
  return (
    <div className="dz-pane" data-testid="fragments-panel">
      <Group gap={4} align="flex-end" wrap="nowrap">
        <TextInput
          size="xs"
          label="Save selection as"
          data-testid="fragment-name"
          placeholder="card_row"
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          error={name && !FRAGMENT_RE.test(name) ? 'a-z, 0-9, _ -' : undefined}
        />
        <Button size="xs" data-testid="btn-save-fragment" disabled={!FRAGMENT_RE.test(name) || !ctl.selection.length} onClick={() => void ctl.saveFragment(name).then(() => setName(''))}>
          Save
        </Button>
      </Group>
      <ScrollArea className="dz-scroll">
        {ctl.fragments.map((f) => (
          <button
            key={f.name}
            type="button"
            className="dz-palette-item"
            data-testid={`fragment-item-${f.name}`}
            disabled={!!f.error}
            title={f.error ?? 'Insert a copy (new ids)'}
            onClick={() => void ctl.insertFragment(f.name)}
          >
            {f.name} {f.error ? <Text span size="xs" c="red">({f.error})</Text> : <Text span size="xs" c="dimmed">({f.nodes})</Text>}
          </button>
        ))}
        {!ctl.fragments.length && <Text size="xs" c="dimmed">No fragments in design/fragments yet.</Text>}
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ dialogs
export function DraftDialog({ ctl }: { ctl: Controller }) {
  const d = ctl.draft;
  return (
    <Modal opened={!!d} onClose={() => {}} withCloseButton={false} closeOnClickOutside={false} closeOnEscape={false} title="Unsaved changes found" centered>
      <div data-testid="dialog-draft">
        <Text size="sm">
          The Designer stopped before saving {d?.commands ?? 0} change(s) to this project (made on revision {d?.base_revision ?? '?'}). Restore them, or discard them and keep the saved design?
        </Text>
        <Group justify="flex-end" mt="md">
          <Button variant="default" color="red" data-testid="btn-draft-discard" disabled={!!ctl.busy} onClick={() => void ctl.restoreDraft(false)}>
            Discard
          </Button>
          <Button data-autofocus data-testid="btn-draft-restore" disabled={!!ctl.busy} onClick={() => void ctl.restoreDraft(true)}>
            Restore
          </Button>
        </Group>
      </div>
    </Modal>
  );
}

export function ExternalDialog({ ctl }: { ctl: Controller }) {
  const x = ctl.external;
  const open = !!x && !ctl.draft;
  return (
    <Modal opened={open} onClose={() => ctl.keepMine()} title="The design changed on disk" centered>
      <div data-testid="dialog-external">
        <Text size="sm">
          design/project.json was changed outside the Designer{x?.disk_revision != null ? ` (revision ${x.disk_revision} on disk)` : ''}.
          {ctl.sync.dirty ? ' Reloading discards your unsaved changes.' : ''}
        </Text>
        <Group justify="flex-end" mt="md">
          <Button variant="default" data-testid="btn-external-keep" onClick={() => ctl.keepMine()}>
            Keep mine
          </Button>
          <Button color={ctl.sync.dirty ? 'red' : undefined} data-testid="btn-external-reload" disabled={!!ctl.busy} onClick={() => void ctl.reloadFromDisk()}>
            Reload from disk
          </Button>
        </Group>
      </div>
    </Modal>
  );
}

export function AdoptWizard({ ctl }: { ctl: Controller }) {
  const a = ctl.adopt;
  const r = a.result;
  const adoptable = !!r && r.pages.some((p) => p.adopted);
  return (
    <Modal opened={a.open} onClose={() => ctl.closeAdopt()} title="Adopt a code-managed project" size="lg" centered>
      <Stack gap="xs" data-testid="adopt-wizard">
        <Text size="sm">
          Reads the project's Python files (never imports or runs them) and finds pages built from literal <code>ui.*</code> calls. Pages with other code stay
          code-managed; nothing is written until you adopt.
        </Text>
        <Group gap={4}>
          <Button size="xs" variant="default" data-testid="btn-adopt-choose" disabled={!!ctl.busy} onClick={() => void ctl.adoptCheck()}>
            Choose folder…
          </Button>
          <Text size="xs" data-testid="adopt-path">{a.path ?? 'no folder chosen'}</Text>
        </Group>
        {a.error && <Text size="xs" c="red" data-testid="adopt-error">{a.error}</Text>}
        {r && (
          <ScrollArea.Autosize mah={320}>
            {r.pages.map((p) => (
              <div key={`${p.file}:${p.route}`} className="dz-prop" data-testid={`adopt-page-${p.route}`} data-adopted={String(p.adopted)}>
                <Group gap={4}>
                  <Badge size="xs" color={p.adopted ? 'green' : 'gray'}>{p.adopted ? 'adoptable' : 'stays code-managed'}</Badge>
                  <Text size="xs" fw={600}>{p.route}</Text>
                  <Text size="xs" c="dimmed">{p.title ?? ''} · {p.file}</Text>
                </Group>
                {p.diagnostics.map((d, i) => (
                  <Text key={i} size="xs" c="orange" data-testid="adopt-diagnostic">
                    {d.file}:{d.line} {d.code}: {d.message}
                  </Text>
                ))}
              </div>
            ))}
            {(r.diagnostics ?? []).map((d, i) => (
              <Text key={i} size="xs" c="orange" data-testid="adopt-diagnostic">
                {d.file}:{d.line} {d.code}: {d.message}
              </Text>
            ))}
            {!r.pages.length && <Text size="xs" c="dimmed">No page registrations found.</Text>}
          </ScrollArea.Autosize>
        )}
        <Group justify="flex-end">
          <Button variant="default" data-testid="btn-adopt-keep" onClick={() => ctl.closeAdopt()}>
            Keep code-managed
          </Button>
          <Button data-testid="btn-adopt-apply" disabled={!adoptable || !!ctl.busy} onClick={() => void ctl.adoptApply()}>
            Adopt {r ? r.pages.filter((p) => p.adopted).length : 0} page(s)
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
