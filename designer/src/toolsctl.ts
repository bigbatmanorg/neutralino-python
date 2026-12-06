// F06 workbench state over the RPCs: launcher and recent projects, the New
// wizard, project settings, generation diff, jobs (with approval), the
// distribution wizard, data inspector, user library and palette favourites.
import { rpc, toolsRpc, type LibraryInfo, type ProjectSettings } from './rpc.ts';
import {
  Jobs,
  WIZARD_STEPS,
  createParams,
  errText,
  finished,
  createdState,
  loadFavourites,
  newWizard,
  planFiles,
  saveFavourites,
  toggle,
  wizardErrors,
  type DataPreview,
  type FeatureInfo,
  type PlanFile,
  type RecentProject,
  type TemplateInfo,
  type Wizard,
} from './tools.ts';
import type { Controller } from './controller.ts';
import type { DesignerState, JsonObject } from './types.ts';
import { topLevel } from './clipboard.ts';

export const LIBRARY_FILE = 'neutralino-fragments.json';

const storage = (): Storage | null => {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
};

export class Productivity {
  readonly jobs: Jobs;
  recent: RecentProject[] = [];
  recentError: string | null = null;
  wizard: Wizard | null = null;
  templates: TemplateInfo[] = [];
  features: FeatureInfo[] = [];
  plan: PlanFile[] | null = null;
  wizardError: string | null = null;
  settings: ProjectSettings | null = null;
  settingsError: string | null = null;
  diff: PlanFile[] | null = null;
  diffError: string | null = null;
  data: DataPreview | null = null;
  dataError: string | null = null;
  library: { path: string | null; info: LibraryInfo | null; error: string | null } = { path: null, info: null, error: null };
  favourites: string[] = loadFavourites(storage());
  /** A job kind waiting for the user's approval. */
  jobAsk: string | null = null;
  distribute: { open: boolean; job: string | null } = { open: false, job: null };
  private ctl: Controller;

  constructor(ctl: Controller) {
    this.ctl = ctl;
    this.jobs = new Jobs(toolsRpc, () => ctl.changed());
  }

  private fail(where: 'recentError' | 'wizardError' | 'settingsError' | 'diffError' | 'dataError', e: unknown) {
    this[where] = errText(e);
    this.ctl.changed();
  }

  // ------------------------------------------------------------ launcher
  async loadRecent() {
    try {
      this.recent = (await rpc.recent()).projects;
      this.recentError = null;
    } catch (e) {
      this.recent = [];
      this.fail('recentError', e);
    }
    this.ctl.changed();
  }

  forget(path: string) {
    return this.ctl.task('Forget', async () => {
      this.recent = (await rpc.forget(path)).projects;
    });
  }

  openRecent(path: string) {
    return this.ctl.task('Open', async () => {
      this.opened(await rpc.open(path), `Opened ${path}`);
    });
  }

  private opened(state: DesignerState, message: string) {
    this.ctl.sync.load(state);
    this.ctl.log.clear();
    this.ctl.message = message;
    this.settings = null;
    this.diff = null;
    void this.ctl.refreshFragments();
    void this.loadRecent();
  }

  // ------------------------------------------------------------ New wizard
  async openWizard() {
    this.wizard = newWizard();
    this.plan = null;
    this.wizardError = null;
    this.ctl.changed();
    try {
      const t = await rpc.templates();
      this.templates = t.templates;
      this.features = t.features;
    } catch (e) {
      this.fail('wizardError', e);
    }
    this.ctl.changed();
  }

  closeWizard() {
    this.wizard = null;
    this.ctl.changed();
  }

  setWizard(patch: Partial<Wizard>) {
    if (!this.wizard) return;
    this.wizard = { ...this.wizard, ...patch };
    if (patch.step === undefined) this.plan = null; // the plan belongs to the choice it was made for
    this.ctl.changed();
  }

  toggleFeature(name: string) {
    if (this.wizard) this.setWizard({ features: toggle(this.wizard.features, name) });
  }

  wizardFolder() {
    return this.ctl.task('Choose folder', async () => {
      const { path } = await rpc.chooseFolder('Choose an empty folder for the new project');
      if (path) this.setWizard({ path, name: this.wizard?.name || (path.split(/[\\/]/).pop() ?? '') });
    });
  }

  get wizardProblems(): string[] {
    return this.wizard ? wizardErrors(this.wizard, this.features) : [];
  }

  wizardMove(delta: 1 | -1) {
    const w = this.wizard;
    if (!w) return;
    const i = WIZARD_STEPS.indexOf(w.step) + delta;
    if (i < 0 || i >= WIZARD_STEPS.length) return;
    this.setWizard({ step: WIZARD_STEPS[i] });
    if (WIZARD_STEPS[i] === 'plan') void this.wizardPlan();
  }

  /** Dry run: the files the generator would write (nothing is written). */
  wizardPlan() {
    const w = this.wizard;
    if (!w || this.wizardProblems.length) return Promise.resolve();
    return this.ctl.task('Plan', async () => {
      this.wizardError = null;
      try {
        this.plan = planFiles(await rpc.create(createParams(w, true)));
      } catch (e) {
        this.plan = null;
        this.wizardError = errText(e);
      }
    });
  }

  /** Only after the user approved the plan in the page. */
  wizardApprove() {
    const w = this.wizard;
    if (!w || !this.plan) return Promise.resolve();
    return this.ctl.task('Create', async () => {
      try {
        const r = await rpc.create(createParams(w, false));
        const state = createdState(r);
        this.wizard = null;
        if (state) this.opened(state as unknown as DesignerState, `Created ${w.path} from ${w.template}`);
        else {
          // a code-managed project: no design to open (Adopt… can take its pages over)
          this.ctl.message = `Created ${w.path} from ${w.template} (code-managed: edit it in your editor or use Adopt…)`;
          await this.loadRecent();
        }
      } catch (e) {
        this.wizardError = errText(e);
      }
    });
  }

  // ------------------------------------------------------------ project settings and diff
  async loadSettings() {
    try {
      this.settings = await rpc.projectSettings();
      this.settingsError = null;
    } catch (e) {
      this.fail('settingsError', e);
    }
    this.ctl.changed();
  }

  /** True when saved; a refused save keeps the error (and the page its draft). */
  async saveSettings(changes: JsonObject): Promise<boolean> {
    let ok = false;
    await this.ctl.task('Settings', async () => {
      try {
        this.settings = await rpc.projectSettings(changes);
        this.settingsError = null;
        this.ctl.message = 'Project settings saved';
        ok = true;
      } catch (e) {
        this.settingsError = errText(e);
      }
    });
    return ok;
  }

  async loadDiff() {
    try {
      this.diff = (await rpc.planDiff()).files;
      this.diffError = null;
    } catch (e) {
      this.diff = null;
      this.fail('diffError', e);
    }
    this.ctl.changed();
  }

  openEditor(path: string, line?: number) {
    return rpc.openEditor(path, line).then(
      () => this.ctl.say(`Opened ${path}${line ? `:${line}` : ''} in the editor`),
      (e) => this.ctl.say(`Open in editor failed: ${errText(e)}`),
    );
  }

  // ------------------------------------------------------------ jobs and distribution
  askJob(kind: string | null) {
    this.jobAsk = kind;
    this.ctl.changed();
  }

  /** Only after the user approved in the page's dialog. */
  async startJob(kind: string) {
    this.jobAsk = null;
    await this.ctl.sync.whenIdle();
    if (this.ctl.sync.dirty) await this.ctl.save(); // a job runs what is on disk
    const job = await this.jobs.start(kind);
    if (job) this.follow();
    return job;
  }

  selectJob(id: string) {
    this.jobs.select(id);
    this.follow();
  }

  /** The job shown in the Jobs panel. */
  cancelJob() {
    return this.jobs.cancel(this.jobs.selected).then(() => this.follow());
  }

  /** The distribution wizard's build, whichever job the Jobs panel shows. */
  cancelBuild() {
    return this.jobs.cancel(this.distribute.job).then(() => this.follow());
  }

  private follow() {
    this.jobs.follow();
  }

  copyLog() {
    const text = this.jobs.text();
    return navigator.clipboard.writeText(text).then(
      () => this.ctl.say(`Copied ${this.jobs.lines.length} log line(s)`),
      (e) => this.ctl.say(`Copy failed: ${errText(e)}`),
    );
  }

  openDistribute(open: boolean) {
    // a running build stays shown; a finished one makes room for a new build
    const keep = open && !this.buildDone ? this.distribute.job : null;
    this.distribute = { open, job: open ? keep : this.buildDone ? null : this.distribute.job };
    this.ctl.changed();
  }

  async approveBuild() {
    const job = await this.startJob('build');
    this.distribute = { open: true, job: job?.id ?? null };
    this.ctl.changed();
  }

  get buildDone(): boolean {
    const j = this.jobs.jobs.find((x) => x.id === this.distribute.job);
    return !!j && finished(j.status);
  }

  // ------------------------------------------------------------ data inspector
  inspectData(params: JsonObject) {
    return this.ctl.task('Inspect data', async () => {
      try {
        this.data = await rpc.inspectData(params);
        this.dataError = null;
      } catch (e) {
        this.data = null;
        this.dataError = errText(e);
      }
    });
  }

  // ------------------------------------------------------------ user library and favourites
  chooseLibrary() {
    return this.ctl.task('Library', async () => {
      // the library is one JSON file; the only native picker the Designer has
      // chooses folders, so the file lives in the chosen folder
      const { path: folder } = await rpc.chooseFolder('Choose a folder for your fragment library');
      if (!folder) return;
      const path = `${folder.replace(/[\\/]+$/, '')}/${LIBRARY_FILE}`;
      this.library = { path, info: null, error: null };
      await this.loadLibrary();
    });
  }

  async loadLibrary() {
    const path = this.library.path;
    if (!path) return;
    try {
      this.library = { path, info: await rpc.library(path), error: null };
    } catch (e) {
      this.library = { path, info: null, error: errText(e) };
    }
    this.ctl.changed();
  }

  saveToLibrary(name: string) {
    const path = this.library.path;
    const p = this.ctl.page;
    if (!path || !p) return Promise.resolve();
    const nodes = topLevel(p.root, this.ctl.selection);
    if (!nodes.length) {
      this.ctl.say('Select components to save to the library');
      return Promise.resolve();
    }
    return this.ctl.task('Save to library', async () => {
      await this.ctl.sync.whenIdle();
      await rpc.librarySave(path, name, p.id, nodes);
      this.ctl.message = `Saved ${name} to the library`;
      await this.loadLibrary();
    });
  }

  /** Inserted as a copy (new ids), like project fragments. */
  insertFromLibrary(name: string) {
    const path = this.library.path;
    if (!path) return Promise.resolve();
    return this.ctl.task('Insert from library', async () => {
      const f = await rpc.libraryFragment(path, name);
      this.ctl.paste(JSON.stringify({ format: 'neutralino-designer/nodes', version: 1, page: this.ctl.pageId, nodes: f.nodes }));
    });
  }

  toggleFavourite(type: string) {
    this.favourites = toggle(this.favourites, type).sort();
    saveFavourites(storage(), this.favourites);
    this.ctl.changed();
  }
}
