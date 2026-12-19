import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, finalize } from 'rxjs';

import { API } from './api';
import { QUIET } from './error.interceptor';
import { RunItem, SkillRun } from './models';
import { PaletteService } from './palette.service';

const POLL_MS = 2000;
const quiet = { context: new HttpContext().set(QUIET, true) };
const PLAY = 'M8 5v14l11-7z';

/** A run's state dot: orange running, green done, quiet otherwise. */
export const runDot = (status?: RunItem['status']): string =>
  status === 'running' ? 'bg-accent' : status === 'done' ? 'bg-ok' : 'bg-line-strong';

/** The command a run shows: `/skill args`. */
export const command = (skill: string, args = ''): string => `/${skill}${args ? ' ' + args : ''}`;

/**
 * Skill runs: the recent runs as a signal, the run log's selected run, and the
 * ⌘K "Run /<skill>" entries. Polls only while a run is running, so an idle
 * Hired makes no requests.
 */
@Injectable({ providedIn: 'root' })
export class RunsService {
  private readonly http = inject(HttpClient);
  private readonly palette = inject(PaletteService);

  readonly runs = signal<RunItem[]>([]);
  readonly running = computed(() => this.runs().filter((run) => run.status === 'running'));
  readonly selected = signal<SkillRun | null>(null);
  readonly logOpen = signal(false);
  /** Skills with a start or cancel request in flight, so a double click sends one. */
  readonly pending = signal<ReadonlySet<string>>(new Set());
  private timer?: ReturnType<typeof setTimeout>;
  private wanted?: number;

  /**
   * After sign-in: the skills for ⌘K and the recent runs. Quiet, since runs may
   * just be unavailable; then ⌘K offers one entry that asks again out loud, so
   * the error toast says why (Docker, no Job Search folder).
   */
  load(loud = false): void {
    this.http.get<string[]>(`${API}/api/runs/skills`, loud ? {} : quiet).subscribe({
      next: (skills) =>
        this.palette.runs.set(
          skills.map((skill) => ({ key: `run-${skill}`, label: `Run /${skill}`, icon: PLAY, run: () => this.start(skill) })),
        ),
      error: () =>
        this.palette.runs.set([{ key: 'run-unavailable', label: 'Runs unavailable: why?', icon: PLAY, run: () => this.load(true) }]),
    });
    this.refresh();
  }

  /** Not quiet: a 503 toasts why runs are unavailable. */
  start(skill: string, args = ''): void {
    this.startWith(skill, () => this.http.post<SkillRun>(`${API}/api/runs`, { skill, args }));
  }

  /**
   * Starts `skill` through another endpoint that returns its run (Open source's
   * Start also marks the pick), with start's double-click guard and log.
   * `done` runs after the run started.
   */
  startWith(skill: string, request: () => Observable<SkillRun>, done?: () => void): void {
    if (!this.hold(skill)) return;
    request().pipe(finalize(() => this.release(skill))).subscribe((run) => {
      this.selected.set(run);
      this.logOpen.set(true);
      this.refresh();
      done?.();
    });
  }

  /** Not quiet: a failed cancel should say so. */
  cancel(run: Pick<RunItem, 'id' | 'skill'>): void {
    if (!this.hold(run.skill)) return;
    // Up to a few seconds: the server waits for the process group to die.
    this.http.post<SkillRun>(`${API}/api/runs/${run.id}/cancel`, {}).pipe(finalize(() => this.release(run.skill))).subscribe((done) => {
      if (done.id === this.selected()?.id) this.selected.set(done);
      this.refresh();
    });
  }

  private hold(skill: string): boolean {
    if (this.pending().has(skill)) return false;
    this.pending.update((skills) => new Set(skills).add(skill));
    return true;
  }

  private release(skill: string): void {
    this.pending.update((skills) => {
      const next = new Set(skills);
      next.delete(skill);
      return next;
    });
  }

  open(): void {
    this.logOpen.set(true);
    // A running run first: that is what the footer was showing.
    const id = this.running()[0]?.id ?? this.selected()?.id ?? this.runs()[0]?.id;
    if (id !== undefined) this.select(id);
  }

  select(id: number): void {
    this.wanted = id;
    // A slow reply for a run clicked earlier must not replace the one clicked last.
    this.http.get<SkillRun>(`${API}/api/runs/${id}`, quiet).subscribe((run) => run.id === this.wanted && this.selected.set(run));
  }

  /** One run, quietly: a caller following its own run polls this. */
  get(id: number) {
    return this.http.get<SkillRun>(`${API}/api/runs/${id}`, quiet);
  }

  /** On sign-out: no polling, nothing of the last session left on screen. */
  reset(): void {
    clearTimeout(this.timer);
    this.runs.set([]);
    this.selected.set(null);
    this.logOpen.set(false);
    this.palette.runs.set([]);
  }

  /** The recent runs again, polling while any runs: the footer shows them. */
  refresh(): void {
    clearTimeout(this.timer);
    this.http.get<RunItem[]>(`${API}/api/runs?limit=20`, quiet).subscribe({
      next: (list) => {
        this.runs.set(list);
        const shown = this.selected();
        // The open run's output grows while it runs; fetch it once more as it ends.
        if (this.logOpen() && shown?.status === 'running') this.select(shown.id);
        if (list.some((run) => run.status === 'running')) this.poll();
      },
      // A blip mid-run keeps trying; nothing running means nothing to wait for.
      // A 401 means signed out: stop.
      error: (err: HttpErrorResponse) => err.status !== 401 && this.running().length && this.poll(),
    });
  }

  private poll(): void {
    this.timer = setTimeout(() => this.refresh(), POLL_MS);
  }
}
