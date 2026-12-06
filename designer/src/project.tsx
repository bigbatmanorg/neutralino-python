// F06 side panels: project settings and the generation diff, the data
// inspector (explicitly given sample data only) and the user fragment library.
import { useEffect, useState } from 'react';
import { Button, Group, ScrollArea, Stack, Text, TextInput, Textarea } from '@mantine/core';
import type { Controller } from './controller.ts';
import { PlanTable } from './launcher.tsx';
import { previewTable } from './tools.ts';
import type { Json, JsonObject } from './types.ts';

const FRAGMENT_RE = /^[a-z][a-z0-9_-]{0,63}$/;

function SettingsPanel({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const s = t.settings;
  const [draft, setDraft] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!s) void t.loadSettings();
  }, [s, t]);
  const identity = (s?.identity ?? {}) as JsonObject;
  const updates = (s?.updates ?? {}) as JsonObject;
  // designer_project_settings changes: {name?, id?, updates_repo?} (app.toml through the planner)
  const current: Record<string, string> = { name: String(identity.name ?? ''), id: String(identity.id ?? ''), updates_repo: String(updates?.repository ?? '') };
  const changed = Object.fromEntries(Object.entries(draft).filter(([k, v]) => v !== current[k]));
  const field = (k: string, label: string) => (
    <TextInput key={k} size="xs" label={label} data-testid={`setting-${k}`} value={draft[k] ?? current[k]} onChange={(e) => setDraft({ ...draft, [k]: e.currentTarget.value })} />
  );
  return (
    <div data-testid="settings-panel">
      <Text size="xs" fw={600}>Identity</Text>
      {t.settingsError && <Text size="xs" c="red" data-testid="settings-error">{t.settingsError}</Text>}
      {field('name', 'name')}
      {field('id', 'application id')}
      {field('updates_repo', 'update repository (owner/name, optional)')}
      {Object.entries(identity)
        .filter(([k]) => k !== 'name' && k !== 'id')
        .map(([k, v]) => <Text key={k} size="xs">{k}: <code>{String(v)}</code></Text>)}
      <Group gap={4} mt={4}>
        <Button size="compact-xs" data-testid="btn-settings-save" disabled={!Object.keys(changed).length || !!ctl.busy} onClick={() => void t.saveSettings(changed).then(() => setDraft({}))}>
          Save settings
        </Button>
        <Button size="compact-xs" variant="default" onClick={() => void t.loadSettings().then(() => setDraft({}))}>Reload</Button>
      </Group>
      {s &&
        Object.entries(s)
          .filter(([k]) => k !== 'identity')
          .map(([k, v]) => (
            <div key={k} className="dz-prop" data-testid={`settings-${k}`}>
              <Text size="xs" fw={600} mt={6}>{k}</Text>
              <pre className="dz-docs-example">{JSON.stringify(v ?? null, null, 1)}</pre>
            </div>
          ))}
    </div>
  );
}

function DiffPanel({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const changes = (t.diff ?? []).filter((f) => f.action !== 'unchanged');
  return (
    <div data-testid="diff-panel" data-count={t.diff ? changes.length : ''}>
      <Group gap={4} mt="sm">
        <Text size="xs" fw={600}>Generated files</Text>
        <Button size="compact-xs" variant="default" data-testid="btn-diff" onClick={() => void t.loadDiff()}>Compare with disk</Button>
      </Group>
      <Text size="xs" c="dimmed">What saving would write; a conflict is a file changed outside the Designer.</Text>
      {t.diffError && <Text size="xs" c="red" data-testid="diff-error">{t.diffError}</Text>}
      {t.diff && <PlanTable files={changes} ctl={ctl} testid="diff" />}
    </div>
  );
}

export function ProjectPanel({ ctl }: { ctl: Controller }) {
  if (!ctl.sync.confirmed?.project) return <div className="dz-pane"><Text size="xs" c="dimmed">No project.</Text></div>;
  return (
    <div className="dz-pane">
      <ScrollArea className="dz-scroll">
        <SettingsPanel ctl={ctl} />
        <DiffPanel ctl={ctl} />
      </ScrollArea>
    </div>
  );
}

const cell = (v: Json) => (v === null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v));

export function DataInspector({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const [text, setText] = useState('');
  const [job, setJob] = useState('');
  const [path, setPath] = useState('');
  let parsed: { ok: true; value: Json } | { ok: false; error: string } | null = null;
  if (text.trim())
    try {
      parsed = { ok: true, value: JSON.parse(text) as Json };
    } catch (e) {
      parsed = { ok: false, error: String((e as Error).message) };
    }
  const d = t.data;
  const table = d ? previewTable(d) : null;
  return (
    <div className="dz-pane" data-testid="data-inspector">
      <ScrollArea className="dz-scroll">
        <Text size="xs" c="dimmed">Preview sample data you paste here or a file a job wrote. Nothing is fetched on its own.</Text>
        <Textarea size="xs" label="JSON value" autosize minRows={3} maxRows={8} data-testid="data-input" value={text} onChange={(e) => setText(e.currentTarget.value)} error={parsed && !parsed.ok ? parsed.error : undefined} />
        <Button size="compact-xs" mt={4} data-testid="btn-data-preview" disabled={!parsed?.ok || !!ctl.busy} onClick={() => parsed?.ok && void t.inspectData({ value: parsed.value })}>
          Preview value
        </Button>
        <Group gap={4} align="flex-end" wrap="nowrap" mt={6}>
          <TextInput size="xs" label="job" w={70} value={job} onChange={(e) => setJob(e.currentTarget.value)} />
          <TextInput size="xs" label="file" placeholder="out/result.json" value={path} onChange={(e) => setPath(e.currentTarget.value)} />
          <Button size="compact-xs" disabled={!job || !path || !!ctl.busy} onClick={() => void t.inspectData({ job, path })}>Preview</Button>
        </Group>
        {t.dataError && <Text size="xs" c="red" data-testid="data-error">{t.dataError}</Text>}
        {d && (
          <div data-testid="data-preview" data-kind={d.kind}>
            <Text size="xs" fw={600} mt={6}>{d.kind}{d.total !== undefined ? ` · ${d.total} row(s)` : ''}{d.truncated ? ' (truncated)' : ''}</Text>
            {table ? (
              <table className="dz-plan">
                <thead><tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>
                  {table.rows.map((r, i) => (
                    <tr key={i} data-testid="data-row">{r.map((v, j) => <td key={j}>{cell(v)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <pre className="dz-docs-example">{d.text ?? JSON.stringify(d.json ?? null, null, 1)}</pre>
            )}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}

export function LibraryPanel({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const lib = t.library;
  const [name, setName] = useState('');
  return (
    <div className="dz-pane" data-testid="library-panel">
      <Stack gap={4}>
        <Group gap={4}>
          <Button size="compact-xs" variant="default" data-testid="btn-library-choose" disabled={!!ctl.busy} onClick={() => void t.chooseLibrary()}>Choose library…</Button>
        </Group>
        <Text size="xs" c="dimmed" truncate data-testid="library-path">{lib.path ?? 'No library folder chosen'}</Text>
        {lib.error && <Text size="xs" c="red" data-testid="library-error">{lib.error}</Text>}
        {lib.path && (
          <Group gap={4} align="flex-end" wrap="nowrap">
            <TextInput size="xs" style={{ flex: 1, minWidth: 0 }} label="Save selection as" data-testid="library-name" value={name} onChange={(e) => setName(e.currentTarget.value)} error={name && !FRAGMENT_RE.test(name) ? 'a-z, 0-9, _ -' : undefined} />
            <Button size="xs" style={{ flex: 'none' }} data-testid="btn-library-save" disabled={!FRAGMENT_RE.test(name) || !ctl.selection.length} onClick={() => void t.saveToLibrary(name).then(() => setName(''))}>Save</Button>
          </Group>
        )}
      </Stack>
      <ScrollArea className="dz-scroll">
        {(lib.info?.fragments ?? []).map((f) => (
          <button
            key={f.name}
            type="button"
            className="dz-palette-item"
            data-testid={`library-item-${f.name}`}
            disabled={!!f.error || !ctl.sync.confirmed?.project}
            title={f.error ?? 'Insert a copy (new ids)'}
            onClick={() => void t.insertFromLibrary(f.name)}
          >
            {f.name} {f.error ? <Text span size="xs" c="red">({f.error})</Text> : f.nodes !== undefined && <Text span size="xs" c="dimmed">({f.nodes})</Text>}
          </button>
        ))}
        {lib.info && !lib.info.fragments.length && <Text size="xs" c="dimmed">The library is empty.</Text>}
      </ScrollArea>
    </div>
  );
}
