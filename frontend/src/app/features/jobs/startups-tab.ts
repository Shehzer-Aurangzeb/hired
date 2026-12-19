import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';

import { day } from '../../core/dates';
import { JobsService, Startup, StartupsPage } from '../../core/jobs.service';
import { ToastService } from '../../core/toast.service';

/**
 * Jobs, the Startups tab: the startups the scout found, in the Matches list
 * and detail pattern. Skip (D) as on Matches; Reach out moves a startup under
 * "Reached out" below the open ones, and Undo brings it back.
 */
@Component({
  selector: 'app-startups-tab',
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './startups-tab.html',
  host: { '(document:keydown)': 'onKey($event)' },
})
export class StartupsTab {
  private readonly jobs = inject(JobsService);
  private readonly toast = inject(ToastService);

  readonly page = input.required<StartupsPage>();
  /** A startup's id once it is gone, so the page drops it. */
  readonly removed = output<number>();
  /** A startup was reached out or undone, so the page reloads the list and counts. */
  readonly changed = output();
  readonly selectedId = signal<number | null>(null);
  readonly busy = signal(false);
  readonly day = day;

  readonly selected = computed(() => {
    const startups = this.page().startups;
    return startups.find((s) => s.id === this.selectedId()) ?? startups[0] ?? null;
  });

  /** "jobs page" text can be a URL followed by notes: the first URL in it, if any. */
  link(text: string | null): string | null {
    return text?.match(/https?:\/\/[^\s),]+/)?.[0] ?? null;
  }

  /** D skips, as on Matches: not while typing, with a dialog open, a modifier held, or busy. */
  onKey(event: KeyboardEvent): void {
    const s = this.selected();
    const target = event.target;
    if (
      !s ||
      this.busy() ||
      event.repeat ||
      event.metaKey ||
      event.ctrlKey ||
      event.altKey ||
      event.isComposing ||
      event.key.toLowerCase() !== 'd' ||
      document.querySelector('dialog[open]') ||
      (target instanceof HTMLElement && target.closest('input, textarea, select, [contenteditable]'))
    ) {
      return;
    }
    event.preventDefault();
    this.skip(s);
  }

  /** Deletes the startup for good and selects the next one (else the one before). */
  skip(s: Startup): void {
    const list = this.page().startups;
    const at = list.indexOf(s);
    const gone = () => {
      this.selectedId.set((list[at + 1] ?? list[at - 1])?.id ?? null);
      this.removed.emit(s.id);
    };
    this.busy.set(true);
    this.jobs.skipStartup(s.id).subscribe({
      next: () => {
        this.busy.set(false);
        gone();
      },
      error: (error: HttpErrorResponse) => {
        this.busy.set(false);
        if (error.status === 404) return gone(); // already gone
        this.toast.error(`Could not skip ${s.name}. Try again.`);
      },
    });
  }

  /** Reach out (or Undo). Reaching out selects the next open startup, as Skip does. */
  reachOut(s: Startup, reached: boolean): void {
    const open = this.page().startups.filter((x) => !x.reached_out_at);
    const at = open.indexOf(s);
    this.busy.set(true);
    this.jobs.reachOut(s.id, reached).subscribe({
      next: () => {
        this.busy.set(false);
        if (reached) this.selectedId.set((open[at + 1] ?? open[at - 1] ?? s).id);
        this.changed.emit();
      },
      error: (error: HttpErrorResponse) => {
        this.busy.set(false);
        if (error.status === 404) return this.changed.emit(); // gone: an import or another tab
        this.toast.error(`Could not ${reached ? 'reach out to' : 'undo'} ${s.name}. Try again.`);
      },
    });
  }
}
