import { ChangeDetectionStrategy, Component, DestroyRef, ElementRef, effect, inject, signal, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Observable } from 'rxjs';

import { ago } from '../core/dates';
import { RunItem, RunStatus } from '../core/models';
import { RunsService, command } from '../core/runs.service';
import { ToastService } from '../core/toast.service';
import { Job, STEP_LABEL, WorkService, jobState } from '../core/work.service';
import { Icon } from './icon';
import { RunButton } from './run-button';

const DOT: Record<RunStatus, string> = {
  running: 'bg-accent',
  done: 'bg-ok',
  failed: 'bg-danger',
  cancelled: 'bg-line-strong',
  interrupted: 'bg-line-strong',
};

const TIME = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' });

/** A job's dot: orange while it needs Shehzar or runs, green done, red failed, quiet queued. */
const JOB_DOT: Record<Job['status'], string> = {
  waiting: 'bg-accent',
  queued: 'bg-line-strong',
  running: 'bg-accent',
  done: 'bg-ok',
  failed: 'bg-danger',
};

const MIN_POSTING = 80; // as work.py

/**
 * The run log drawer: Jobs (work Hired does for an application, GLOSSARY.md:
 * Job) above the Runs list, then the selected job's steps or the selected
 * run's command, times and output.
 */
@Component({
  selector: 'app-run-log',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RunButton, RouterLink],
  template: `
    <dialog
      #dialog
      class="run-log"
      aria-labelledby="run-log-title"
      (close)="runs.logOpen.set(false)"
      (click)="$event.target === dialog && dialog.close()"
    >
      <div class="flex h-full flex-col gap-5 overflow-y-auto p-5">
        <div class="flex items-center justify-between">
          <h2 id="run-log-title" class="text-[15px] font-semibold">Run log</h2>
          <button type="button" class="btn btn-ghost" aria-label="Close" (click)="dialog.close()">
            <app-icon name="x" [size]="14" />
          </button>
        </div>

        @if (work.jobs().length) {
          <section class="flex flex-col gap-1" aria-labelledby="jobs-title">
            <h3 id="jobs-title" class="text-[13px] font-semibold">
              Jobs
              @if (work.waiting().length) {
                <span class="text-accent-fg font-normal"> · {{ work.waiting().length }} {{ work.waiting().length === 1 ? 'needs its' : 'need their' }} posting</span>
              }
            </h3>
            @for (job of work.jobs(); track job.id) {
              <button
                type="button"
                class="nav-item text-[12.5px]"
                [class.active]="job.id === work.selectedId()"
                [attr.aria-current]="job.id === work.selectedId()"
                (click)="work.selectedId.set(job.id)"
              >
                <span class="size-1.5 shrink-0 rounded-full" [class]="jobDot[job.status]" aria-hidden="true"></span>
                <span class="min-w-0 flex-1 truncate text-left">{{ job.company }} · {{ job.role }}</span>
                <span class="shrink-0" [class]="job.status === 'waiting' ? 'text-accent-fg' : 'text-fg-subtle'">{{ jobState(job) }}</span>
              </button>
            }
          </section>
        }

        <section class="flex flex-col gap-1" aria-labelledby="runs-title">
          <h3 id="runs-title" class="text-[13px] font-semibold">Runs</h3>
          @for (run of runs.runs(); track run.id) {
            <button
              type="button"
              class="nav-item text-[12.5px]"
              [class.active]="!work.selected() && run.id === runs.selected()?.id"
              [attr.aria-current]="!work.selected() && run.id === runs.selected()?.id"
              (click)="work.selectedId.set(null); runs.select(run.id)"
            >
              <span class="size-1.5 shrink-0 rounded-full" [class]="dot[run.status]" aria-hidden="true"></span>
              <span class="flex-1 text-left font-mono">/{{ run.skill }}</span>
              <span class="text-fg-subtle">{{ state(run) }}</span>
            </button>
          } @empty {
            <p class="text-fg-subtle text-[13px]">No runs yet. Start one from ⌘K.</p>
          }
        </section>

        @if (work.selected(); as job) {
          <section class="border-line flex flex-col gap-4 border-t pt-4" aria-label="Selected job">
            <div class="flex flex-col gap-0.5">
              <p class="text-[14px] font-semibold">{{ job.company }}</p>
              <p class="text-fg-muted text-[13px]">{{ job.role }}</p>
            </div>

            <ol class="flex flex-col gap-2" aria-live="polite">
              @for (step of job.steps; track step; let i = $index) {
                <li class="flex items-center gap-2.5 text-[13px]" [attr.aria-current]="i === job.at && job.status !== 'done' ? 'step' : null">
                  @if (i < job.at || job.status === 'done') {
                    <span class="bg-ok-soft text-ok flex size-5 shrink-0 items-center justify-center rounded-full" aria-hidden="true">
                      <app-icon name="check" [size]="12" />
                    </span>
                    <span class="text-fg-muted">{{ label(step).done }}</span>
                  } @else if (i === job.at && job.status === 'failed') {
                    <span class="bg-danger-soft text-danger flex size-5 shrink-0 items-center justify-center rounded-full" aria-hidden="true">
                      <app-icon name="x" [size]="12" />
                    </span>
                    <span class="font-medium">{{ label(step).doing }} failed</span>
                  } @else if (i === job.at) {
                    <span class="flex size-5 shrink-0 items-center justify-center" aria-hidden="true">
                      <span class="bg-accent size-2 rounded-full" [class.motion-safe:animate-pulse]="job.status === 'running'"></span>
                    </span>
                    <span class="font-medium" [class.text-accent-fg]="job.status === 'waiting'">
                      {{ job.status === 'queued' ? label(step).doing + ' (queued, another job runs first)' : label(step).doing }}
                    </span>
                  } @else {
                    <span class="flex size-5 shrink-0 items-center justify-center" aria-hidden="true">
                      <span class="bg-line-strong size-1.5 rounded-full"></span>
                    </span>
                    <span class="text-fg-subtle">{{ label(step).doing }}</span>
                  }
                </li>
              }
            </ol>

            @if (job.status === 'waiting') {
              <div class="flex flex-col gap-2">
                <div class="flex items-center justify-between gap-2">
                  <label for="job-posting" class="text-[13px] font-medium">Posting text</label>
                  @if (job.url) {
                    <a class="btn btn-outline !min-h-[30px] !px-2.5 !py-1 text-[12.5px]" [href]="job.url" target="_blank" rel="noopener">
                      Open posting
                      <app-icon name="external" [size]="12" />
                    </a>
                  }
                </div>
                <textarea
                  id="job-posting"
                  class="field min-h-40 resize-y"
                  aria-describedby="job-posting-help"
                  [value]="posting()"
                  (input)="posting.set($any($event.target).value)"
                ></textarea>
                <p id="job-posting-help" class="text-fg-subtle text-[12px]">
                  Copy the whole posting from the page: the requirements, not just the title.
                </p>
                <div class="flex items-center gap-2">
                  <button type="button" class="btn btn-primary" [disabled]="busy() || posting().trim().length < minPosting" (click)="start(job)">
                    {{ busy() ? 'Starting…' : 'Start' }}
                  </button>
                  <button type="button" class="btn btn-ghost text-danger ml-auto" [disabled]="busy()" (click)="deleteIt(job)">
                    <app-icon name="trash" [size]="14" />
                    Delete it
                  </button>
                </div>
              </div>
            } @else if (job.status === 'failed') {
              <p class="bg-danger-soft text-danger rounded-md px-3 py-2 text-[13px]" role="alert">{{ job.error }}</p>
              <div>
                <button type="button" class="btn btn-outline" [disabled]="busy()" (click)="retry(job)">
                  <app-icon name="refresh" [size]="14" />
                  {{ busy() ? 'Retrying…' : 'Retry' }}
                </button>
              </div>
            }

            @if (job.application_id && (job.status === 'done' || job.status === 'failed')) {
              <a class="text-accent-fg text-[13px] font-medium hover:underline" [routerLink]="['/applications', job.application_id]"
                 (click)="close()">
                Open the application
                @if (job.has_pdf) {
                  · CV ready
                }
              </a>
            }
            <p class="text-fg-muted text-[12px]">
              Kept {{ time(job.created_at) }}
              @if (job.finished_at) {
                · {{ job.status === 'done' ? 'finished' : 'stopped' }} {{ time(job.finished_at) }}
              }
            </p>
          </section>
        } @else if (runs.selected(); as run) {
          <section class="border-line flex min-h-0 flex-col gap-3 border-t pt-4" aria-label="Selected run">
            <p class="flex items-center gap-2 text-[13px]" aria-live="polite">
              <span class="size-1.5 rounded-full" [class]="dot[run.status]" aria-hidden="true"></span>
              <span class="font-medium capitalize">{{ run.status }}</span>
              @if (run.exit_code !== null) {
                <span class="text-fg-subtle">exit {{ run.exit_code }}</span>
              }
            </p>
            <div class="flex flex-wrap items-center gap-2">
              @if (run.status === 'running') {
                <code class="font-mono text-[13px]">{{ command(run.skill, run.args) }}</code>
                <button
                  type="button"
                  class="btn btn-outline ml-auto"
                  [disabled]="runs.pending().has(run.skill)"
                  (click)="runs.cancel(run)"
                >
                  {{ runs.pending().has(run.skill) ? 'Cancelling…' : 'Cancel' }}
                </button>
              } @else {
                <app-run-button [skill]="run.skill" [args]="run.args" label="Run again" />
              }
            </div>
            <p class="text-fg-muted text-[12px]">
              Started {{ time(run.started_at) }}
              @if (run.finished_at) {
                · finished {{ time(run.finished_at) }}
              }
            </p>
            @if (run.error) {
              <p class="bg-danger-soft text-danger rounded-md px-3 py-2 text-[13px]" role="alert">{{ run.error }}</p>
            }
            <pre
              class="bg-raised border-line rounded-card overflow-x-auto border p-3 font-mono text-[12px] leading-relaxed whitespace-pre-wrap"
            >{{ run.output || (run.status === 'running' ? 'Waiting for output…' : 'No output.') }}</pre>
          </section>
        }
      </div>
    </dialog>
  `,
})
export class RunLog {
  protected readonly runs = inject(RunsService);
  protected readonly work = inject(WorkService);
  private readonly toast = inject(ToastService);
  protected readonly jobDot = JOB_DOT;
  protected readonly jobState = jobState;
  protected readonly minPosting = MIN_POSTING;
  protected readonly posting = signal('');
  protected readonly busy = signal(false);
  protected readonly dot = DOT;
  protected readonly command = command;
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    effect(() => {
      const dialog = this.dialog().nativeElement;
      if (this.runs.logOpen() && !dialog.open) dialog.showModal();
      if (!this.runs.logOpen() && dialog.open) dialog.close();
    });
    inject(DestroyRef).onDestroy(() => this.runs.logOpen.set(false));
    // Another job selected: its own, empty paste box.
    effect(() => {
      this.work.selectedId();
      this.posting.set('');
    });
  }

  protected label(step: string): { doing: string; done: string } {
    return STEP_LABEL[step] ?? { doing: step, done: step };
  }

  protected close(): void {
    this.runs.logOpen.set(false);
  }

  protected start(job: Job): void {
    const text = this.posting().trim();
    if (text.length < MIN_POSTING || this.busy()) return;
    this.act(this.work.givePosting(job, text));
  }

  protected retry(job: Job): void {
    this.act(this.work.retry(job));
  }

  /** Confirmed first: the application goes, and the role is skipped for good. */
  protected deleteIt(job: Job): void {
    if (!confirm(`Delete the ${job.company} application? The role is skipped, so it won't come back as a match.`)) return;
    this.act(this.work.deleteIt(job), () => {
      this.work.selectedId.set(null);
      this.toast.ok(`Deleted ${job.company}. The role is skipped.`);
    });
  }

  /** The interceptor toasts why a call failed (too short, already started); the list is fetched again. */
  private act(call: Observable<unknown>, done?: () => void): void {
    this.busy.set(true);
    call.subscribe({
      next: () => {
        this.busy.set(false);
        done?.();
      },
      error: () => {
        this.busy.set(false);
        this.work.refresh();
      },
    });
  }

  protected state(run: RunItem): string {
    return run.status === 'done' ? ago(run.finished_at) : run.status;
  }

  protected time(iso: string): string {
    return TIME.format(new Date(iso));
  }
}
