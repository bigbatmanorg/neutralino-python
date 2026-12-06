// F06 Jobs/Log panel (start with approval, cancel, copy log, open a source
// line in the editor) and the build-only distribution wizard.
import { useEffect, useRef, useState } from 'react';
import { Badge, Button, Group, Modal, ScrollArea, Select, Stack, Text } from '@mantine/core';
import type { Controller } from './controller.ts';
import { JOB_KINDS, finished, sourceRef, type Job } from './tools.ts';

const DESCRIBE: Record<string, string> = {
  run: 'starts the app as a separate process',
  watch: 'starts the app and restarts it when its files change',
  test: "runs the project's tests",
  build: 'builds a portable package of the app (nothing is published)',
};

const color = (j: Job) =>
  !finished(j.status) ? 'blue' : j.status === 'cancelled' || j.status === 'killed' ? 'gray' : j.exit_code === 0 ? 'green' : 'red';

export function JobsPane({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const j = t.jobs;
  const [kind, setKind] = useState<string>('test');
  const open = !!ctl.sync.confirmed?.project;
  const cur = j.current;
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [j.lines.length]);
  return (
    <div className="dz-pane dz-jobs" data-testid="jobs-panel">
      <Group gap={4} wrap="wrap" className="dz-title">
        <span>Jobs</span>
        <Select size="xs" w={90} searchable data-testid="job-kind" data={[...JOB_KINDS]} value={kind} onChange={(v) => v && setKind(v)} allowDeselect={false} comboboxProps={{ withinPortal: true }} />
        <Button size="compact-xs" data-testid="btn-job-start" disabled={!open} onClick={() => t.askJob(kind)}>Start…</Button>
        <Button size="compact-xs" color="red" variant="light" data-testid="btn-job-cancel" disabled={!cur || finished(cur.status)} onClick={() => void t.cancelJob()}>Cancel</Button>
        <Button size="compact-xs" variant="default" data-testid="btn-job-copy" disabled={!j.lines.length} onClick={() => void t.copyLog()}>Copy log</Button>
      </Group>
      {j.error && <Text size="xs" c="red" data-testid="job-error">{j.error}</Text>}
      <Group gap={4} className="dz-job-list">
        {j.jobs.map((x) => (
          <Badge
            key={x.id}
            component="button"
            size="sm"
            variant={x.id === j.selected ? 'filled' : 'light'}
            color={color(x)}
            data-testid={`job-${x.id}`}
            data-status={x.status}
            data-exit={x.exit_code ?? ''}
            onClick={() => t.selectJob(x.id)}
            title={(x.argv ?? []).join(' ')}
          >
            {x.kind} {x.status}{x.exit_code !== null && x.exit_code !== undefined ? ` (${x.exit_code})` : ''}
          </Badge>
        ))}
        {!j.jobs.length && <Text size="xs" c="dimmed">No jobs yet.</Text>}
      </Group>
      <ScrollArea className="dz-scroll">
        {j.dropped > 0 && <Text size="xs" c="dimmed">{j.dropped} older lines dropped</Text>}
        {j.lines.map((l) => {
          const ref = sourceRef(l.text);
          return (
            <div key={l.seq} className={`dz-log-entry${l.stream === 'stderr' ? ' is-stderr' : ''}`} data-testid="job-line">
              {l.text}
              {ref && (
                <button type="button" className="dz-link" data-testid="job-open-editor" onClick={() => void t.openEditor(ref.path, ref.line)}>
                  open {ref.path.split(/[\\/]/).pop()}:{ref.line}
                </button>
              )}
            </div>
          );
        })}
        <div ref={end} />
      </ScrollArea>
    </div>
  );
}

export function JobConfirm({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const kind = t.jobAsk;
  return (
    <Modal opened={!!kind} onClose={() => t.askJob(null)} title={`Start a ${kind ?? ''} job?`} centered>
      <Text size="sm" data-testid="job-confirm-text">
        This saves the project and {DESCRIBE[kind ?? ''] ?? 'runs a command'} with <code>uv run</code>. The project's own code runs with your user's rights.
      </Text>
      <Group justify="flex-end" mt="md">
        <Button variant="default" data-testid="btn-job-confirm-cancel" onClick={() => t.askJob(null)}>Cancel</Button>
        <Button data-testid="btn-job-confirm" onClick={() => kind && void t.startJob(kind)}>Start</Button>
      </Group>
    </Modal>
  );
}

export function DistributeWizard({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const d = t.distribute;
  const job = t.jobs.jobs.find((x) => x.id === d.job) ?? null;
  const done = t.buildDone;
  const showing = !!job && t.jobs.selected === job.id;
  return (
    <Modal opened={d.open} onClose={() => t.openDistribute(false)} title="Build a distributable package" size="lg" centered>
      <Stack gap="xs" data-testid="distribute-wizard" data-state={!job ? 'confirm' : done ? 'done' : 'building'}>
        <Text size="sm">
          Builds a portable package of the saved project into its <code>dist</code> folder. Nothing is uploaded or published; releasing stays a separate,
          explicit step.
        </Text>
        {t.jobs.error && <Text size="xs" c="red" data-testid="distribute-error">{t.jobs.error}</Text>}
        {job && (
          <Group gap={4}>
            <Badge color={color(job)} data-testid="distribute-status">{job.status}{job.exit_code !== null && job.exit_code !== undefined ? ` (${job.exit_code})` : ''}</Badge>
            {showing && <Text size="xs" c="dimmed">{t.jobs.lines.at(-1)?.text ?? ''}</Text>}
          </Group>
        )}
        {done && showing && (
          <div data-testid="distribute-artifacts">
            {t.jobs.artifacts.map((a) => (
              <div key={a.path} className="dz-prop" data-testid="artifact">
                <code>{a.path}</code>
                <Text size="xs" c="dimmed" className="dz-mono">sha256 {a.sha256}</Text>
              </div>
            ))}
            {!t.jobs.artifacts.length && <Text size="xs" c="orange">The build finished without artifacts; see its log in the Jobs panel.</Text>}
          </div>
        )}
        <Group justify="flex-end">
          {job && !done && (
            <Button variant="light" color="red" data-testid="distribute-cancel" onClick={() => void t.cancelBuild()}>Cancel build</Button>
          )}
          <Button variant="default" data-testid="distribute-close" onClick={() => t.openDistribute(false)}>Close</Button>
          {!job && (
            <Button data-testid="distribute-build" disabled={!ctl.sync.confirmed?.project} onClick={() => void t.approveBuild()}>
              Build
            </Button>
          )}
        </Group>
      </Stack>
    </Modal>
  );
}
