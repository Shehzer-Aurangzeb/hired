import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { ActivatedRoute, RouterLink, RouterLinkActive } from '@angular/router';
import { Observable, Subscription, tap } from 'rxjs';

import { day } from '../../core/dates';
import { Board, JobMatch, JobsService, MatchesPage, StartupsPage } from '../../core/jobs.service';
import { RunsService } from '../../core/runs.service';
import { WorkService } from '../../core/work.service';
import { ToastService } from '../../core/toast.service';
import { TodayService } from '../../core/today.service';
import { RunButton } from '../../shared/run-button';
import { BoardsTab } from './boards-tab';
import { StartupsTab } from './startups-tab';

/** Rating chip tones, as Theme A's status colours: Strong ok, Good info, Stretch warn. */
const TONE: Record<JobMatch['rating'], string> = {
  Strong: 'bg-ok-soft text-ok',
  Good: 'bg-info-soft text-info',
  Stretch: 'bg-warn-soft text-warn',
};

/** Selection moves. Lowercase k is up; Shift+K (the K the button shows) keeps. */
const STEPS: Record<string, number> = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 };

/**
 * Jobs, with its tabs as routes: Matches (/jobs), Startups (/jobs/startups,
 * startups-tab.ts) and Boards (/jobs/boards, boards-tab.ts).
 * The Matches tab (Jobs artboard): the matches the job-search rounds
 * found, a card list and the selected one's detail, with Keep and make CV,
 * Keep only, Skip and Skip company in the footer. K keeps and makes a CV, D skips,
 * arrows or j/k move the selection.
 */
@Component({
  selector: 'app-jobs-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RouterLinkActive, RunButton, StartupsTab, BoardsTab],
  templateUrl: './jobs-page.html',
  host: { '(document:keydown)': 'onKey($event)' },
})
export class JobsPage {
  private readonly jobs = inject(JobsService);
  private readonly toast = inject(ToastService);
  private readonly runs = inject(RunsService);
  private readonly work = inject(WorkService);
  private readonly today = inject(TodayService);

  /** Which tab, from the route's data. */
  readonly tab: 'matches' | 'startups' | 'boards' = inject(ActivatedRoute).snapshot.data['tab'] ?? 'matches';
  readonly page = signal<MatchesPage | null>(null);
  readonly startups = signal<StartupsPage | null>(null);
  private startupsLoad?: Subscription;
  private boardsLoad?: Subscription;
  readonly failed = signal(false);
  readonly startupsFailed = signal(false);
  readonly boards = signal<Board[] | null>(null);
  readonly boardsFailed = signal(false);
  readonly enabledBoards = computed(() => this.boards()?.filter((b) => b.enabled).length);
  readonly selectedId = signal<number | null>(null);
  readonly busy = signal(false);
  readonly reason = signal('');

  readonly selected = computed(() => {
    const matches = this.page()?.matches ?? [];
    return matches.find((m) => m.id === this.selectedId()) ?? matches[0] ?? null;
  });

  /** Both skills write through cli.py while they run; when one ends, the page reloads. */
  private readonly running = computed(
    () => this.runs.running().filter((run) => run.skill === 'job-search' || run.skill === 'startup-scout').length,
  );

  constructor() {
    this.load();
    // A run just ended: reload, so the page shows what the skill found, and refetch the badges.
    let was = 0;
    effect(() => {
      const now = this.running();
      if (now < was) {
        this.load();
        this.today.changed.next();
      }
      was = now;
    });
  }

  load(): void {
    this.jobs.matches().subscribe({
      next: (page) => {
        this.failed.set(false);
        this.page.set(page);
      },
      error: () => this.failed.set(true),
    });
    // Every tab loads all three, for the tab strip's counts.
    this.loadStartups();
    this.loadBoards();
  }

  /** The server orders boards (enabled first); a newer load cancels the older one, as for startups. */
  loadBoards(): void {
    this.boardsLoad?.unsubscribe();
    this.boardsLoad = this.jobs.boards().subscribe({
      next: (boards) => {
        this.boardsFailed.set(false);
        this.boards.set(boards);
      },
      error: () => this.boardsFailed.set(true),
    });
  }

  /** The server orders startups (open, then reached out) and counts them. */
  loadStartups(): void {
    // A newer load cancels the older one, so a quick Reach out then Undo can't land out of order.
    this.startupsLoad?.unsubscribe();
    this.startupsLoad = this.jobs.startups().subscribe({
      next: (page) => {
        this.startupsFailed.set(false);
        this.startups.set(page);
      },
      error: () => this.startupsFailed.set(true),
    });
  }

  /** The triage keys. Not while typing, with a dialog open (Skip
   *  company, ⌘K, run log), a modifier held, or busy. A held K or D acts once. */
  onKey(event: KeyboardEvent): void {
    const s = this.selected();
    const target = event.target;
    if (
      this.tab !== 'matches' ||
      !s ||
      this.busy() ||
      event.metaKey ||
      event.ctrlKey ||
      event.altKey ||
      event.isComposing ||
      document.querySelector('dialog[open]') ||
      (target instanceof HTMLElement && target.closest('input, textarea, select, [contenteditable]'))
    ) {
      return;
    }
    const key = event.key.toLowerCase(); // Caps Lock sends K and J
    if (key === 'k' && event.shiftKey) {
      if (!event.repeat) this.keep(s, true);
    } else if (key === 'd') {
      if (!event.repeat) this.skip(s);
    } else {
      const matches = this.page()?.matches ?? [];
      const step = STEPS[event.key] ?? STEPS[key];
      const next = step ? matches[matches.indexOf(s) + step] : undefined;
      if (!next) return; // at either end the arrows scroll the page as usual
      this.selectedId.set(next.id);
      // Focus follows the selection, so it scrolls into view and Enter can't reselect the old card.
      document.getElementById(`match-${next.id}`)?.focus();
    }
    event.preventDefault();
  }

  /** Both start a job (the fit, then the CV for Keep and make CV) and open the
   *  run log on it; the page moves on to the next match. */
  keep(m: JobMatch, makeCv: boolean): void {
    const kept = this.jobs.keep(m.id, makeCv).pipe(tap(({ job_id }) => this.work.open(job_id)));
    this.triage(kept, m, 'keep');
  }

  skip(m: JobMatch): void {
    this.triage(this.jobs.skip(m.id), m, 'skip');
  }

  openBlock(dialog: HTMLDialogElement): void {
    this.reason.set('');
    dialog.showModal();
  }

  block(m: JobMatch, dialog: HTMLDialogElement): void {
    const reason = this.reason().trim();
    if (!reason) return;
    this.triage(this.jobs.block(m.id, reason), m, 'skip the company', () => dialog.close());
  }

  /** Drops the removed matches from the list and selects the one after `m`. */
  private triage(call: Observable<{ removed: number[] }>, m: JobMatch, what: string, done?: () => void): void {
    this.busy.set(true);
    call.subscribe({
      next: ({ removed }) => {
        this.busy.set(false);
        done?.();
        this.today.changed.next(); // the side menu's Jobs badge
        const page = this.page();
        if (!page) return;
        const at = page.matches.findIndex((x) => x.id === m.id);
        const gone = (x: JobMatch) => removed.includes(x.id);
        const matches = page.matches.filter((x) => !gone(x));
        this.page.set({ ...page, header: { ...page.header, count: matches.length }, matches });
        // The first survivor after `m`, else the last one: a block can remove rows before it too.
        this.selectedId.set((page.matches.slice(at).find((x) => !gone(x)) ?? matches.at(-1))?.id ?? null);
      },
      error: (error: HttpErrorResponse) => {
        this.busy.set(false);
        if (error.status === 404) {
          done?.();
          return this.load(); // already gone: an import or another tab
        }
        this.toast.error(`Could not ${what} ${m.company}. Try again.`);
      },
    });
  }

  /** A skipped startup leaves the list and the tab's count. */
  dropStartup(id: number): void {
    const page = this.startups();
    if (!page) return;
    const startups = page.startups.filter((s) => s.id !== id);
    const open = startups.filter((s) => !s.reached_out_at).length;
    const reached_out = startups.length - open;
    this.startups.set({ ...page, header: { ...page.header, open, reached_out }, startups });
    this.today.changed.next(); // the side menu's Startups badge
  }

  /** Reach out or Undo: reload the list and counts, and the side menu's Startups badge. */
  startupsChanged(): void {
    this.loadStartups();
    this.today.changed.next();
  }

  tone(m: JobMatch): string {
    return TONE[m.rating];
  }

  readonly day = day;
}
