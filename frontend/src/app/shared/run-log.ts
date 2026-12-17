import { ChangeDetectionStrategy, Component, DestroyRef, ElementRef, effect, inject, viewChild } from '@angular/core';

import { ago } from '../core/dates';
import { RunItem, RunStatus } from '../core/models';
import { RunsService, command } from '../core/runs.service';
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

/** The run log drawer: the Runs list, then the selected run's command, times and output. */
@Component({
  selector: 'app-run-log',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RunButton],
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

        <section class="flex flex-col gap-1" aria-labelledby="runs-title">
          <h3 id="runs-title" class="text-[13px] font-semibold">Runs</h3>
          @for (run of runs.runs(); track run.id) {
            <button
              type="button"
              class="nav-item text-[12.5px]"
              [class.active]="run.id === runs.selected()?.id"
              [attr.aria-current]="run.id === runs.selected()?.id"
              (click)="runs.select(run.id)"
            >
              <span class="size-1.5 shrink-0 rounded-full" [class]="dot[run.status]" aria-hidden="true"></span>
              <span class="flex-1 text-left font-mono">/{{ run.skill }}</span>
              <span class="text-fg-subtle">{{ state(run) }}</span>
            </button>
          } @empty {
            <p class="text-fg-subtle text-[13px]">No runs yet. Start one from ⌘K.</p>
          }
        </section>

        @if (runs.selected(); as run) {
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
  }

  protected state(run: RunItem): string {
    return run.status === 'done' ? ago(run.finished_at) : run.status;
  }

  protected time(iso: string): string {
    return TIME.format(new Date(iso));
  }
}
