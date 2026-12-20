import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { finalize } from 'rxjs';

import { ago, dateTime } from '../../core/dates';
import { DiffLine, RunItem } from '../../core/models';
import { RunsService, runDot } from '../../core/runs.service';
import { SkillBackup, SkillDetail, SkillsList, SkillsService } from '../../core/skills.service';
import { RunButton } from '../../shared/run-button';

/**
 * Skills: every skill in the Job Search folder, read only, with Run (Skills
 * artboard, with "Change this skill" for "Edit SKILL.md": a skill changes only
 * through a skill change, a read-only chat with Claude, ADR 0007). Under the
 * skills, the voice documents, read only.
 */
@Component({
  selector: 'app-skills-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RunButton],
  templateUrl: './skills-page.html',
})
export class SkillsPage {
  private readonly skills = inject(SkillsService);
  protected readonly runs = inject(RunsService);

  readonly list = signal<SkillsList | null>(null);
  /** The server's reason the page can't load (no Job Search folder), shown in its place. */
  readonly error = signal('');
  /** A skill's name, or a document's file name. */
  readonly picked = signal<{ kind: 'skill' | 'doc'; name: string } | null>(null);
  readonly skill = signal<SkillDetail | null>(null);
  readonly doc = signal<{ name: string; text: string } | null>(null);
  readonly args = signal('');
  /** A failed skill or document read, shown in the detail pane so the list stays usable. */
  readonly detailError = signal('');

  readonly item = computed(() => this.list()?.skills.find((s) => s.name === this.skill()?.name) ?? null);
  /** The runs list is newest first and updates as runs start; the page's copy covers older runs. */
  readonly lastRun = computed<RunItem | null>(() => {
    const name = this.skill()?.name;
    return this.runs.runs().find((run) => run.skill === name && !run.internal) ?? this.skill()?.last_run ?? null;
  });
  readonly dot = computed(() => runDot(this.lastRun()?.status));
  /** Skills whose summary is missing or out of date: "Summarize all (N)". */
  readonly stale = computed(() => this.list()?.skills.filter((s) => s.stale).length ?? 0);
  /** Summary runs still going, from the runs service's polled list. */
  private readonly summarizing = computed(
    () => new Set(this.runs.runs().filter((run) => run.args === 'summarize' && run.status === 'running').map((run) => run.skill)),
  );
  /** Summary runs and change turns that have ended, by id: a new one means a summary or a chat may have changed. */
  private readonly ended = computed(() => this.runs.runs().filter((run) => run.internal && run.status !== 'running').map((run) => run.id));
  /** Disables Summarize while asked for or running. */
  readonly busy = (name: string) => this.summarizing().has(name) || this.runs.pending().has(name);
  /** Summarize all's request is out. */
  readonly summarizingAll = signal(false);

  /** The chat panel: shown for an open change, or after "Change this skill" before the first message. */
  readonly chatOpen = signal(false);
  readonly change = computed(() => this.skill()?.change ?? null);
  readonly message = signal('');
  /** A Send or Discard request is out. */
  readonly sending = signal(false);
  /** The change's latest turn is running; the polled runs list is fresher than the stored change. */
  readonly turnRunning = computed(() => {
    const run = this.change()?.run;
    if (!run) return false;
    return (this.runs.runs().find((r) => r.id === run.id) ?? run).status === 'running';
  });

  /** The proposal Back to chat put away; the next write-up's differs and shows. */
  // The server clears the proposal on the next chat message; until then a reload shows it again.
  readonly dismissed = signal('');
  readonly proposal = computed(() => {
    const proposal = this.change()?.proposal ?? '';
    return proposal && proposal !== this.dismissed() ? proposal : '';
  });
  readonly diff = computed(() => (this.proposal() ? lineDiff((this.skill()?.text ?? '').replace(/\r\n/g, '\n'), this.proposal()) : []));
  /** Write it up needs a session: Claude has answered at least once. */
  readonly canWriteUp = computed(() => !!this.change()?.messages.some((m) => m.role === 'claude'));

  constructor() {
    this.skills.list().subscribe({
      next: (list) => {
        this.list.set(list);
        if (list.skills.length) this.pickSkill(list.skills[0].name);
      },
      error: (err: HttpErrorResponse) => this.error.set(reason(err)),
    });
    // A summary run or change turn ended since the last poll: read the list and the shown skill again.
    // ponytail: the runs list is the newest 20, so a summary run older than that is missed until reload.
    let seen: Set<number> | null = null;
    effect(() => {
      const ended = this.ended();
      if (seen && ended.some((id) => !seen!.has(id))) untracked(() => this.reload());
      seen = new Set(ended);
    });
  }

  summarize(name: string): void {
    this.runs.startWith(name, () => this.skills.summarize(name));
  }

  summarizeAll(): void {
    this.summarizingAll.set(true);
    this.skills
      .summarizeAll()
      .pipe(finalize(() => this.summarizingAll.set(false)))
      .subscribe(() => this.runs.refresh());
  }

  /** Sends the next chat message: the first starts the change, later ones continue it. */
  send(): void {
    const name = this.skill()?.name;
    const message = this.message().trim();
    if (!name || !message || this.sending() || this.turnRunning()) return;
    this.sending.set(true);
    this.skills
      .change(name, message)
      .pipe(finalize(() => this.sending.set(false)))
      .subscribe(() => {
        this.message.set('');
        // The runs poll follows the turn; its end reloads the change (the effect above).
        this.runs.refresh();
        this.reload();
      });
  }

  /** Asks Claude for the whole new SKILL.md; the turn's end reloads the change with its proposal. */
  writeUp(): void {
    const name = this.skill()?.name;
    if (!name || this.sending() || this.turnRunning()) return;
    this.sending.set(true);
    this.dismissed.set(''); // a write-up identical to the one put away still shows
    this.skills
      .writeUp(name)
      .pipe(finalize(() => this.sending.set(false)))
      .subscribe(() => {
        this.runs.refresh();
        this.reload();
      });
  }

  approve(): void {
    const name = this.skill()?.name;
    if (!name || this.sending()) return;
    this.sending.set(true);
    this.skills
      .approve(name)
      .pipe(finalize(() => this.sending.set(false)))
      .subscribe(() => {
        this.chatOpen.set(false);
        this.runs.refresh();
        this.reload();
      });
  }

  discard(): void {
    const name = this.skill()?.name;
    if (!name || !confirm('Discard this change? The chat is forgotten; SKILL.md stays as it is.')) return;
    this.sending.set(true);
    this.skills
      .discard(name)
      .pipe(finalize(() => this.sending.set(false)))
      .subscribe(() => {
        this.chatOpen.set(false);
        this.message.set('');
        this.reload();
      });
  }

  /** Writes an earlier version over SKILL.md (the current one is backed up first), then shows it. */
  revert(backup: SkillBackup): void {
    const name = this.skill()?.name;
    if (!name || this.sending()) return;
    if (!confirm(`Revert /${name} to the version from ${dateTime(backup.time)}? The current SKILL.md is kept as a backup.`)) return;
    this.sending.set(true);
    this.skills
      .revert(name, backup.name)
      .pipe(finalize(() => this.sending.set(false)))
      .subscribe(() => this.reload());
  }

  private reload(): void {
    this.skills.list().subscribe((list) => this.list.set(list));
    const name = this.skill()?.name;
    if (name) this.skills.get(name).subscribe((detail) => this.skill()?.name === name && this.skill.set(detail));
  }

  pickSkill(name: string): void {
    this.picked.set({ kind: 'skill', name });
    this.args.set('');
    this.chatOpen.set(false);
    this.message.set('');
    // Cleared first, so Run never points at the previously shown skill.
    this.skill.set(null);
    this.detailError.set('');
    this.skills.get(name).subscribe({
      next: (detail) => this.picked()?.name === name && this.skill.set(detail),
      error: (err: HttpErrorResponse) => this.picked()?.name === name && this.detailError.set(reason(err)),
    });
  }

  pickDoc(name: string): void {
    this.picked.set({ kind: 'doc', name });
    this.doc.set(null);
    this.detailError.set('');
    this.skills.document(name).subscribe({
      next: (doc) => this.picked()?.name === name && this.doc.set(doc),
      error: (err: HttpErrorResponse) => this.picked()?.name === name && this.detailError.set(reason(err)),
    });
  }

  openRun(run: RunItem): void {
    this.runs.logOpen.set(true);
    this.runs.select(run.id);
  }

  ago = ago;
  stamp = dateTime;
}

/** A line diff of `a` to `b` by longest common subsequence. */
// ponytail: O(lines²) table, fine for a SKILL.md; Myers if files grow to thousands of lines.
function lineDiff(a: string, b: string): DiffLine[] {
  const x = a.split('\n');
  const y = b.split('\n');
  const lcs = Array.from({ length: x.length + 1 }, () => new Array<number>(y.length + 1).fill(0));
  for (let i = x.length - 1; i >= 0; i--)
    for (let j = y.length - 1; j >= 0; j--) lcs[i][j] = x[i] === y[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const lines: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < x.length || j < y.length) {
    if (i < x.length && j < y.length && x[i] === y[j]) {
      lines.push({ op: ' ', text: x[i++] });
      j++;
    } else if (j < y.length && (i === x.length || lcs[i][j + 1] > lcs[i + 1][j])) {
      lines.push({ op: '+', text: y[j++] });
    } else {
      lines.push({ op: '-', text: x[i++] });
    }
  }
  return lines;
}

function reason(err: HttpErrorResponse): string {
  const detail = err.error?.detail;
  return typeof detail === 'string' ? detail : `Could not load the skills (${err.status}).`;
}
