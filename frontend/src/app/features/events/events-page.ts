import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';

import { EventAction, EventsPage as Page, EventsService, HubEvent } from '../../core/events.service';
import { RunsService } from '../../core/runs.service';
import { TodayService } from '../../core/today.service';
import { Icon } from '../../shared/icon';
import { markdown } from '../../shared/markdown';
import { RunButton } from '../../shared/run-button';

type Filter = 'all' | 'hackathon' | 'meetup';

/** The skills that write this page's data through cli.py while they run. */
const EVENT_SKILLS = ['hackathons', 'volunteer-search'];

/** The notes' labels the details panel lays out on its own; any other label is listed after them. */
const LAID_OUT = ['What it is', 'What to expect', "How it's judged", 'Who can enter', 'Fit'];

/** "Mon" from "2027-01-25": parsed as UTC midnight, so shown in UTC. */
const WEEKDAY = new Intl.DateTimeFormat('en', { weekday: 'short', timeZone: 'UTC' });

/**
 * Events: upcoming hackathons and meetups by month, with fit and status
 * (Events artboard). Join marks one joined (Clear undoes it); Skip takes it off the page.
 */
@Component({
  selector: 'app-events-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RunButton],
  templateUrl: './events-page.html',
})
export class EventsPage {
  private readonly events = inject(EventsService);
  private readonly runs = inject(RunsService);
  private readonly today = inject(TodayService);

  readonly page = signal<Page | null>(null);
  readonly failed = signal(false);
  readonly decideFailed = signal(false);
  readonly filter = signal<Filter>('all');
  readonly filters: { id: Filter; label: string }[] = [
    { id: 'all', label: 'All' },
    { id: 'hackathon', label: 'Hackathons' },
    { id: 'meetup', label: 'Meetups' },
  ];
  /** Events opened to show their notes. */
  readonly open = signal(new Set<number>());
  readonly md = markdown;
  readonly bars = Array.from({ length: 10 }, (_, i) => i);

  /** The months, each with only the filtered kind; empty months dropped. */
  readonly months = computed(() => {
    const f = this.filter();
    return (this.page()?.months ?? [])
      .map((m) => ({ ...m, events: m.events.filter((e) => f === 'all' || e.kind === f) }))
      .filter((m) => m.events.length);
  });

  private readonly running = computed(() => this.runs.running().some((run) => EVENT_SKILLS.includes(run.skill)));

  constructor() {
    this.load();
    // A run just ended: reload, so the page shows what the skill wrote.
    let was = false;
    effect(() => {
      const now = this.running();
      if (was && !now) this.load();
      was = now;
    });
  }

  load(): void {
    this.events.get().subscribe({
      next: (page) => {
        this.failed.set(false);
        this.page.set(page);
      },
      error: () => this.failed.set(true),
    });
  }

  /** Join, Skip or Clear: reload (a skipped event leaves), and the side menu refetches its badges. */
  decide(e: HubEvent, action: EventAction): void {
    this.events.decide(e.id, action).subscribe({
      next: () => {
        this.decideFailed.set(false);
        this.load();
        this.today.changed.next();
      },
      error: () => this.decideFailed.set(true),
    });
  }

  toggle(id: number): void {
    this.open.update((ids) => {
      const next = new Set(ids);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }

  /** A note by its label ("What to expect"), or "". */
  about(e: HubEvent, label: string): string {
    return e.about.find((a) => a.label === label)?.text ?? '';
  }

  /** The notes the panel has no place of its own for. */
  others(e: HubEvent): HubEvent['about'] {
    return e.about.filter((a) => !LAID_OUT.includes(a.label));
  }

  /** Whether the details panel has anything to show beyond the summary line. */
  hasDetails(e: HubEvent): boolean {
    return !!e.log || e.about.some((a) => a.label !== 'What it is');
  }

  /** The weekday under the date: "Mon"; "" with no date. */
  weekday(e: HubEvent): string {
    const first = e.start ?? e.deadline;
    return first ? WEEKDAY.format(Date.parse(first)) : '';
  }

  /** "Runs 18 days", "1-day event", or "" for a deadline or no date (the dates text says it). */
  duration(e: HubEvent): string {
    if (!e.start) return '';
    return e.span === '1 day' ? '1-day event' : `Runs ${e.span}`;
  }

  /** Bar i of the fit meter: filled up to the fit, green at 7 or more. */
  bar(e: HubEvent, i: number): string {
    if (e.fit === null || i >= e.fit) return 'bg-line';
    return e.fit >= 7 ? 'bg-ok' : 'bg-fg';
  }

  /** Suggested and joined are quiet; anything still open to confirm is warn. */
  chip(status: string): string {
    return status === 'suggested' || status === 'joined' ? 'bg-surface text-fg-muted' : 'bg-warn-soft text-warn';
  }
}
