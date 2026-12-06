// F06 launcher (recent projects the user opened) and the New wizard:
// identity -> template -> features -> plan diff -> approve, then the project opens.
import { Badge, Button, Checkbox, Group, Modal, ScrollArea, Stack, Stepper, Text, TextInput, UnstyledButton } from '@mantine/core';
import type { Controller } from './controller.ts';
import { WIZARD_STEPS, recentAction } from './tools.ts';
import type { PlanFile } from './tools.ts';

export function Launcher({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  return (
    <div className="dz-launcher" data-testid="launcher">
      <Text fw={600}>Start</Text>
      <Group gap="xs">
        <Button size="xs" data-testid="launcher-new" disabled={!!ctl.busy} onClick={() => void t.openWizard()}>New from template…</Button>
        <Button size="xs" variant="default" data-testid="launcher-open" disabled={!!ctl.busy} onClick={() => void ctl.openProject()}>Open folder…</Button>
      </Group>
      <Text size="sm" fw={600} mt="sm">Recent projects</Text>
      {t.recentError && <Text size="xs" c="red" data-testid="recent-error">{t.recentError}</Text>}
      {!t.recent.length && !t.recentError && <Text size="xs" c="dimmed">Projects you open or create are listed here.</Text>}
      <ScrollArea.Autosize mah={360}>
        {t.recent.map((p, i) => {
          const action = recentAction(p);
          // a code-managed project has no design to open: Adopt… checks its pages first
          const go = () => void (action === 'adopt' ? ctl.adoptCheck(p.path) : t.openRecent(p.path));
          return (
          <Group key={p.path} gap="xs" wrap="nowrap" className="dz-recent" data-action={action}>
            <UnstyledButton
              className="dz-recent-open"
              data-testid={`recent-${i}`}
              data-path={p.path}
              disabled={action === 'missing' || !!ctl.busy}
              title={action === 'missing' ? 'The folder no longer exists' : action === 'adopt' ? `${p.path} is code-managed: edit it in your editor, or adopt its pages` : `Open ${p.path}`}
              onClick={go}
            >
              <Text size="sm" fw={500}>{p.name}</Text>
              <Text size="xs" c="dimmed" truncate>{p.path}</Text>
            </UnstyledButton>
            {p.sdk_version && <Badge size="xs" variant="light">SDK {p.sdk_version}</Badge>}
            {action === 'missing' && <Badge size="xs" color="red">missing</Badge>}
            {action === 'adopt' && <Badge size="xs" color="gray">code-managed</Badge>}
            {action === 'adopt' && (
              <Button size="compact-xs" variant="light" data-testid={`recent-adopt-${i}`} disabled={!!ctl.busy} onClick={go}>
                Adopt…
              </Button>
            )}
            <Button size="compact-xs" variant="subtle" color="gray" aria-label={`Forget ${p.name}`} data-testid={`recent-forget-${i}`} onClick={() => void t.forget(p.path)}>
              Forget
            </Button>
          </Group>
          );
        })}
      </ScrollArea.Autosize>
    </div>
  );
}

export function PlanTable({ files, ctl, testid }: { files: PlanFile[]; ctl?: Controller; testid: string }) {
  if (!files.length) return <Text size="xs" c="dimmed" data-testid={`${testid}-empty`}>No files.</Text>;
  return (
    <table className="dz-plan" data-testid={testid}>
      <thead>
        <tr><th>action</th><th>path</th><th>owner</th>{ctl && <th />}</tr>
      </thead>
      <tbody>
        {files.map((f) => (
          <tr key={f.path} data-action={f.action} data-testid={`${testid}-row`}>
            <td><Badge size="xs" variant="light" color={f.action === 'conflict' ? 'red' : f.action === 'unchanged' ? 'gray' : 'blue'}>{f.action}</Badge></td>
            <td>
              <code>{f.path}</code>
              {f.expected_sha256 !== undefined && f.expected_sha256 !== f.actual_sha256 && (
                <Text size="xs" c="dimmed">
                  expected {short(f.expected_sha256)} · on disk {short(f.actual_sha256)}
                </Text>
              )}
            </td>
            <td>{f.owner ?? ''}</td>
            {ctl && (
              <td>
                <Button size="compact-xs" variant="subtle" onClick={() => void ctl.tools.openEditor(f.path)}>Edit</Button>
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const short = (s: string | null | undefined) => (s ? s.slice(0, 12) : 'none');

export function NewWizard({ ctl }: { ctl: Controller }) {
  const t = ctl.tools;
  const w = t.wizard;
  const problems = t.wizardProblems;
  const active = w ? WIZARD_STEPS.indexOf(w.step) : 0;
  const stepOk = !w
    ? false
    : w.step === 'identity'
      ? !problems.some((p) => p.startsWith('Choose a folder') || p.startsWith('The name'))
      : w.step === 'features'
        ? !problems.length
        : true;
  return (
    <Modal opened={!!w} onClose={() => t.closeWizard()} title="New project" size="xl" centered>
      {w && (
        <Stack gap="xs" data-testid="wizard-new" data-step={w.step}>
          <Stepper active={active} size="xs">
            <Stepper.Step label="Identity" />
            <Stepper.Step label="Template" />
            <Stepper.Step label="Features" />
            <Stepper.Step label="Plan" />
          </Stepper>
          {w.step === 'identity' && (
            <>
              <Group gap="xs" align="flex-end">
                <Button size="xs" variant="default" data-testid="wizard-folder" onClick={() => void t.wizardFolder()}>Choose folder…</Button>
                <Text size="xs" data-testid="wizard-path">{w.path || 'no folder chosen'}</Text>
              </Group>
              <TextInput size="xs" label="Name" data-testid="wizard-name" value={w.name} onChange={(e) => t.setWizard({ name: e.currentTarget.value })} />
            </>
          )}
          {w.step === 'template' && (
            <ScrollArea.Autosize mah={380}>
              <div className="dz-templates">
                {t.templates.filter((x) => x.id !== 'vanilla').map((x) => (
                  <UnstyledButton
                    key={x.id}
                    className={`dz-template${w.template === x.id ? ' is-selected' : ''}`}
                    data-testid={`template-${x.id}`}
                    aria-pressed={w.template === x.id}
                    onClick={() => t.setWizard({ template: x.id, features: [...(x.features ?? [])] })}
                  >
                    <Text size="sm" fw={600}>{x.title ?? x.id}</Text>
                    <Text size="xs" c="dimmed">{x.description ?? ''}</Text>
                    {x.id === 'designer' && <Badge size="xs" variant="light">opens in the Designer</Badge>}
                    {!!x.capabilities?.length && <Text size="xs" c="orange">{x.capabilities.join('; ')}</Text>}
                  </UnstyledButton>
                ))}
              </div>
            </ScrollArea.Autosize>
          )}
          {w.step === 'features' && (
            <>
              {t.features.map((f) => (
                <Checkbox
                  key={f.name}
                  size="xs"
                  data-testid={`feature-${f.name}`}
                  label={`${f.name}${f.description ? ` — ${f.description}` : ''}${f.requires?.length ? ` (needs ${f.requires.join(', ')})` : ''}`}
                  checked={w.features.includes(f.name)}
                  onChange={() => t.toggleFeature(f.name)}
                />
              ))}
              {w.features.includes('updates') && (
                <TextInput size="xs" label="Update repository (owner/name)" data-testid="wizard-updates-repo" value={w.updates_repo} onChange={(e) => t.setWizard({ updates_repo: e.currentTarget.value })} />
              )}
            </>
          )}
          {w.step === 'plan' && (
            <>
              <Text size="sm">
                Template <b>{w.template}</b>, features {w.features.length ? w.features.join(', ') : 'none'}, in <code>{w.path}</code>. Nothing is written until you approve.
              </Text>
              {t.plan ? <ScrollArea.Autosize mah={320}><PlanTable files={t.plan} testid="wizard-plan" /></ScrollArea.Autosize> : !t.wizardError && <Text size="xs">Planning…</Text>}
            </>
          )}
          {w.step !== 'plan' && w.step !== 'identity' && problems.map((p) => <Text key={p} size="xs" c="orange" data-testid="wizard-problem">{p}</Text>)}
          {t.wizardError && <Text size="xs" c="red" data-testid="wizard-error">{t.wizardError}</Text>}
          <Group justify="space-between">
            <Button variant="default" size="xs" data-testid="wizard-back" disabled={active === 0} onClick={() => t.wizardMove(-1)}>Back</Button>
            {w.step !== 'plan' ? (
              <Button size="xs" data-testid="wizard-next" disabled={!stepOk} onClick={() => t.wizardMove(1)}>Next</Button>
            ) : (
              <Button size="xs" color="green" data-testid="wizard-approve" disabled={!t.plan || !!ctl.busy} onClick={() => void t.wizardApprove()}>
                Create {t.plan?.length ?? 0} file(s)
              </Button>
            )}
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
