import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';

import { HttpErrorResponse } from '@angular/common/http';

import { GithubCheck, GithubStatus, OssPage, OssPick, OssPr, OssService } from '../../core/oss.service';
import { RunsService } from '../../core/runs.service';
import { TodayService } from '../../core/today.service';
import { Icon } from '../../shared/icon';
import { markdown } from '../../shared/markdown';
import { RunButton } from '../../shared/run-button';

/** The skills that write this page's data through cli.py while they run. */
const OSS_SKILLS = ['oss-picks', 'oss-contribute'];

/** "Dec 10" from "2026-12-10": parsed as UTC midnight, so shown in UTC. */
const TIME = new Intl.DateTimeFormat('en', { hour: 'numeric', minute: '2-digit' });

const MONTH_DAY = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', timeZone: 'UTC' });

/**
 * Open source: the Start next card, Other picks, Waiting on review and
 * Shipped (OpenSource artboard).
 * Start marks a pick started and launches /oss-contribute with its issue;
 * Drop hides it for good.
 */
@Component({
  selector: 'app-open-source-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RunButton],
  templateUrl: './open-source-page.html',
})
export class OpenSourcePage {
  private readonly oss = inject(OssService);
  private readonly runs = inject(RunsService);
  private readonly today = inject(TodayService);

  readonly page = signal<OssPage | null>(null);
  readonly failed = signal(false);
  readonly showProjects = signal(false);
  readonly md = markdown;
  /** The last GitHub check, kept across reloads until the next one; never saved. */
  readonly github = signal<GithubCheck | null>(null);
  readonly checkedAt = signal<string | null>(null);
  readonly checking = signal(false);
  readonly checkFailed = signal<string | null>(null);
  /** Whether an oss skill is running: the page reloads when one ends. */
  private readonly ossRunning = computed(() => this.runs.running().some((run) => OSS_SKILLS.includes(run.skill)));

  constructor() {
    this.load();
    // A run just ended: reload, so the page shows what the skill wrote.
    let was = false;
    effect(() => {
      const now = this.ossRunning();
      if (was && !now) this.load();
      was = now;
    });
  }

  load(): void {
    this.oss.get().subscribe({
      next: (page) => {
        this.failed.set(false);
        this.page.set(page);
      },
      error: () => this.failed.set(true),
    });
  }

  /** A pick left the open list: reload, and the side menu refetches its badges. */
  private changed(): void {
    this.load();
    this.today.changed.next();
  }

  /** A closure for the run button, which calls it in place of POST /api/runs. */
  starter(pick: OssPick): () => void {
    return () => this.runs.startWith('oss-contribute', () => this.oss.start(pick.id), () => this.changed());
  }

  checkGithub(): void {
    this.checking.set(true);
    this.checkFailed.set(null);
    this.oss.check().subscribe({
      next: (result) => {
        this.checking.set(false);
        this.github.set(result);
        this.checkedAt.set(TIME.format(new Date()));
        this.checkFailed.set(result.error);
      },
      error: (error: HttpErrorResponse) => {
        this.checking.set(false);
        this.checkFailed.set(error.error?.detail ?? 'Could not reach GitHub. Try again.');
      },
    });
  }

  pickStatus(pick: OssPick): GithubStatus | null {
    return this.github()?.picks[pick.id] ?? null;
  }

  prStatus(pr: OssPr): GithubStatus | null {
    return this.github()?.prs[pr.id] ?? null;
  }

  tone(status: GithubStatus): string {
    return status.tone === 'ok' ? 'bg-ok-soft text-ok' : status.tone === 'warn' ? 'bg-warn-soft text-warn' : 'bg-surface text-fg-muted';
  }

  drop(pick: OssPick): void {
    this.oss.drop(pick.id).subscribe(() => this.changed());
  }

  /** "~45 min", "~1 h", "~1.5 h". */
  estimate(minutes: number): string {
    return minutes < 60 ? `~${minutes} min` : `~${Math.round(minutes / 6) / 10} h`;
  }

  /** The repo's name without its owner, for labels. */
  name(item: OssPick | OssPr): string {
    return item.repo.split('/').at(-1) ?? item.repo;
  }

  /** "4 picks · 7 PRs waiting on review · 1 merged, 1 adapted · 19 repos watched". */
  summary({ header: h }: OssPage): string {
    return [
      `${h.picks} ${h.picks === 1 ? 'pick' : 'picks'}`,
      `${h.waiting} ${h.waiting === 1 ? 'PR' : 'PRs'} waiting on review`,
      `${h.merged} merged, ${h.adapted} adapted`,
      `${h.watched} ${h.watched === 1 ? 'repo' : 'repos'} watched`,
    ].join(' · ');
  }

  anyFlagged(page: OssPage): boolean {
    return page.waiting.some((pr) => pr.flagged);
  }

  monthDay(day: string | null): string {
    return day ? MONTH_DAY.format(Date.parse(day)) : '';
  }
}
