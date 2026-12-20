import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';

import { API } from './api';
import { QUIET } from './error.interceptor';
import { RunsService } from './runs.service';
import { TodayService } from './today.service';

const POLL_MS = 2000;
const quiet = { context: new HttpContext().set(QUIET, true) };

export type JobStatus = 'waiting' | 'queued' | 'running' | 'done' | 'failed';

/** Work Hired does for one application in the background (backend/app/work.py; GLOSSARY.md: Job). */
export interface Job {
  id: number;
  kind: 'keep';
  /** Step names, e.g. ["posting", "fit", "cv"]; `at` is the current one's index. */
  steps: string[];
  at: number;
  status: JobStatus;
  error: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  application_id: number | null;
  company: string;
  role: string;
  url: string | null;
  /** Null until the fit step has run. */
  fit_score: number | null;
  has_pdf: boolean;
}

/** What each step is called while it runs, and once it is done. */
export const STEP_LABEL: Record<string, { doing: string; done: string }> = {
  posting: { doing: 'Needs the posting', done: 'Got the posting' },
  fit: { doing: 'Checking fit', done: 'Checked the fit' },
  cv: { doing: 'Making CV', done: 'Made the CV' },
};

/** A job's state in a few words: the step it is on, or how it ended. */
export function jobState(job: Job): string {
  if (job.status === 'done') return job.fit_score === null ? 'Done' : `Done · fit ${job.fit_score}/10`;
  if (job.status === 'failed') return 'Failed';
  if (job.status === 'queued') return 'Queued';
  return STEP_LABEL[job.steps[job.at]]?.doing ?? job.steps[job.at];
}

/**
 * Jobs: the recent jobs as a signal, the one shown in the run log, and the
 * calls that move a job on. Polls only while a job is queued or running.
 */
@Injectable({ providedIn: 'root' })
export class WorkService {
  private readonly http = inject(HttpClient);
  private readonly runs = inject(RunsService);
  private readonly today = inject(TodayService);

  readonly jobs = signal<Job[]>([]);
  /** Jobs waiting for their posting text: the count on the run log button. */
  readonly waiting = computed(() => this.jobs().filter((job) => job.status === 'waiting'));
  readonly selectedId = signal<number | null>(null);
  readonly selected = computed(() => this.jobs().find((job) => job.id === this.selectedId()) ?? null);
  private timer?: ReturnType<typeof setTimeout>;

  /** The run log on one job (a Keep just started it, or a Today row asks for a posting). */
  open(id?: number): void {
    this.selectedId.set(id ?? this.waiting()[0]?.id ?? this.jobs()[0]?.id ?? null);
    this.runs.logOpen.set(true);
    this.refresh();
  }

  givePosting(job: Job, text: string): Observable<Job> {
    return this.http.post<Job>(`${API}/api/work/jobs/${job.id}/posting`, { text }).pipe(tap(() => this.changed()));
  }

  retry(job: Job): Observable<Job> {
    return this.http.post<Job>(`${API}/api/work/jobs/${job.id}/retry`, {}).pipe(tap(() => this.changed()));
  }

  /** Delete it: the application goes and the role is remembered as skipped. */
  deleteIt(job: Job): Observable<void> {
    return this.http.delete<void>(`${API}/api/work/jobs/${job.id}`).pipe(tap(() => this.changed()));
  }

  /** On sign-out: no polling, nothing of the last session left. */
  reset(): void {
    clearTimeout(this.timer);
    this.jobs.set([]);
    this.selectedId.set(null);
  }

  /** The jobs again, polling while any is queued or running. */
  refresh(): void {
    clearTimeout(this.timer);
    this.http.get<Job[]>(`${API}/api/work/jobs`, quiet).subscribe({
      next: (jobs) => {
        const was = this.jobs();
        this.jobs.set(jobs);
        // A job just finished: its application changed, and so may Today and the badges.
        if (was.some((old) => isBusy(old) && jobs.some((job) => job.id === old.id && !isBusy(job)))) this.today.changed.next();
        if (jobs.some(isBusy)) this.timer = setTimeout(() => this.refresh(), POLL_MS);
      },
      error: (err: HttpErrorResponse) =>
        err.status !== 401 && this.jobs().some(isBusy) && (this.timer = setTimeout(() => this.refresh(), POLL_MS)),
    });
  }

  private changed(): void {
    this.today.changed.next(); // the "N postings to paste" row
    this.refresh();
  }
}

const isBusy = (job: Job): boolean => job.status === 'queued' || job.status === 'running';
