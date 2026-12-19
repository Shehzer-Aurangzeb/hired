import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';

import { day } from '../../core/dates';
import { Board, JobsService } from '../../core/jobs.service';
import { ToastService } from '../../core/toast.service';

/** Status dots, as Theme A's status colours: use ok, sometimes warn, dead quiet. */
const DOT: Record<Board['status'], string> = { use: 'bg-ok', sometimes: 'bg-warn', dead: 'bg-line-strong' };
const STATUSES = Object.keys(DOT) as Board['status'][];

/** The API's 422: a string, or FastAPI's list of field errors. */
function problem(error: HttpErrorResponse): string {
  const detail = error.error?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${d.loc?.at(-1) ?? 'board'}: ${String(d.msg).replace(/^Value error, /, '')}`).join('; ');
  }
  return error.status === 0 ? 'Cannot reach the backend.' : `Could not save (${error.status}). Try again.`;
}

/**
 * Jobs, the Boards tab: every board job search looks at, as one card with
 * divided rows. Add board opens an inline row, Edit turns a row into a form,
 * and the switch enables or disables it. There is no delete (docs/adr/0004).
 * The forms are native: save reads FormData, so no per-field state.
 */
@Component({
  selector: 'app-boards-tab',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="flex flex-col gap-3">
      <div class="flex justify-end">
        <button type="button" class="btn btn-outline" [disabled]="adding()" (click)="open('new')">Add board</button>
      </div>
      <ul class="card divide-line divide-y overflow-hidden rounded-[14px]" aria-label="Boards">
        @if (adding()) {
          <li class="px-5 py-3.5">
            <ng-container *ngTemplateOutlet="form; context: { $implicit: null }" />
          </li>
        }
        @for (b of boards(); track b.id) {
          <li class="px-5 py-3.5">
            @if (editingId() === b.id) {
              <ng-container *ngTemplateOutlet="form; context: { $implicit: b }" />
            } @else {
              <div
                class="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-1 sm:grid-cols-[minmax(0,13rem)_6.5rem_minmax(0,1fr)_4.5rem_auto]"
              >
                <span class="min-w-0 text-[14px] font-medium break-words" [class.text-fg-muted]="!b.enabled">
                  @if (b.url) {
                    <a class="hover:underline" [href]="b.url" target="_blank" rel="noopener">{{ b.name }}</a>
                  } @else {
                    {{ b.name }}
                  }
                </span>
                <span class="text-fg-muted flex items-center gap-1.5 text-[12.5px] capitalize">
                  <span class="size-1.5 shrink-0 rounded-full {{ dot[b.status] }}" aria-hidden="true"></span>{{ b.status }}
                </span>
                <details class="group col-span-2 min-w-0 sm:col-span-1">
                  <summary class="text-fg-muted cursor-pointer list-none truncate text-[13px] group-open:whitespace-normal group-open:wrap-anywhere">
                    {{ b.notes || 'No notes' }}
                  </summary>
                </details>
                <span class="text-fg-subtle text-[12.5px] tabular-nums" [attr.title]="b.last_searched ? 'Last searched' : null">
                  {{ b.last_searched ? day(b.last_searched) : 'Never' }}
                </span>
                <span class="flex items-center gap-1 justify-self-end">
                  <button type="button" class="btn btn-ghost min-h-8 px-2 py-1 text-[12.5px]" [attr.aria-label]="'Edit ' + b.name" (click)="open(b.id)">
                    Edit
                  </button>
                  <button
                    type="button"
                    role="switch"
                    class="relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                    [class]="b.enabled ? 'bg-ok' : 'bg-line-strong'"
                    [attr.aria-checked]="b.enabled"
                    [attr.aria-label]="'Enable ' + b.name"
                    [disabled]="busy()"
                    (click)="toggle(b)"
                  >
                    <span class="bg-raised size-4 rounded-full shadow-control transition-transform motion-reduce:transition-none" [class]="b.enabled ? 'translate-x-[18px]' : 'translate-x-0.5'"></span>
                  </button>
                </span>
              </div>
            }
          </li>
        } @empty {
          @if (!adding()) {
            <li class="text-fg-subtle px-5 py-3.5 text-[13px]">No boards yet. Add one, or let the job search add them.</li>
          }
        }
      </ul>
    </div>

    <!-- One form for add (b null) and edit. The name is set on add only: the job-search
         skill names boards in board-searched and board set. -->
    <ng-template #form let-b>
      <form class="grid gap-3 sm:grid-cols-[minmax(0,13rem)_minmax(0,1fr)]" (submit)="save($event, b)">
        <div>
          @if (b) {
            <span class="label">Name</span>
            <p class="text-[14px] font-medium break-words">{{ b.name }}</p>
          } @else {
            <label class="label" for="board-name-new">Name</label>
            <input class="field" id="board-name-new" name="name" required />
          }
        </div>
        <div>
          <label class="label" [for]="'board-url-' + (b?.id ?? 'new')">URL</label>
          <input class="field" [id]="'board-url-' + (b?.id ?? 'new')" name="url" inputmode="url" placeholder="https://" [value]="b?.url ?? ''" />
        </div>
        @if (b) {
          <div>
            <label class="label" [for]="'board-status-' + b.id">Status</label>
            <select class="select" [id]="'board-status-' + b.id" name="status">
              @for (s of statuses; track s) {
                <option [value]="s" [selected]="s === b.status">{{ s }}</option>
              }
            </select>
          </div>
        }
        <div [class.sm:col-span-2]="!b">
          <label class="label" [for]="'board-notes-' + (b?.id ?? 'new')">Notes</label>
          <textarea class="field min-h-16" [id]="'board-notes-' + (b?.id ?? 'new')" name="notes" rows="2" [value]="b?.notes ?? ''"></textarea>
        </div>
        @if (error()) {
          <p class="text-danger text-[13px] sm:col-span-2" role="alert">{{ error() }}</p>
        }
        <div class="flex gap-2 sm:col-span-2">
          <button type="submit" class="btn btn-primary" [disabled]="busy()">{{ b ? 'Save' : 'Add board' }}</button>
          <button type="button" class="btn btn-ghost" (click)="close()">Cancel</button>
        </div>
      </form>
    </ng-template>
  `,
  imports: [NgTemplateOutlet],
})
export class BoardsTab {
  private readonly jobs = inject(JobsService);
  private readonly toast = inject(ToastService);

  readonly boards = input.required<Board[]>();
  /** A board was added or edited, so the page reloads the list and its count. */
  readonly changed = output();
  readonly adding = signal(false);
  readonly editingId = signal<number | null>(null);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly dot = DOT;
  readonly statuses = STATUSES;
  readonly day = day;

  /** One open form at a time: 'new' for Add board, else the board's id. */
  open(target: 'new' | number): void {
    this.error.set('');
    this.adding.set(target === 'new');
    this.editingId.set(target === 'new' ? null : target);
  }

  close(): void {
    this.adding.set(false);
    this.editingId.set(null);
  }

  /** The API checks the name and URL; its 422 shows under the form. */
  save(event: SubmitEvent, b: Board | null): void {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target as HTMLFormElement)) as Record<string, string>;
    const fields = { url: data['url'], notes: data['notes'] };
    const call = b
      ? this.jobs.editBoard(b.id, { ...fields, status: data['status'] as Board['status'] })
      : this.jobs.addBoard({ ...fields, name: data['name'] });
    this.write(call, () => this.close(), (error) => this.error.set(problem(error)));
  }

  toggle(b: Board): void {
    this.write(this.jobs.editBoard(b.id, { enabled: !b.enabled }), () => {}, (error) =>
      this.toast.error(`Could not ${b.enabled ? 'disable' : 'enable'} ${b.name}. ${problem(error)}`),
    );
  }

  private write(call: Observable<Board>, done: () => void, failed: (error: HttpErrorResponse) => void): void {
    this.busy.set(true);
    call.subscribe({
      next: () => {
        this.busy.set(false);
        done();
        this.changed.emit();
      },
      error: (error: HttpErrorResponse) => {
        this.busy.set(false);
        if (error.status === 404) {
          // Gone: say so and reload.
          this.close();
          this.toast.error('That board is gone.');
          return this.changed.emit();
        }
        failed(error);
      },
    });
  }
}
