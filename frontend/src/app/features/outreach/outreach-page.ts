import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { Observable } from 'rxjs';

import { day } from '../../core/dates';
import { MESSAGE_KINDS, MessageKind } from '../../core/models';
import { PeoplePage, PeopleService, Person } from '../../core/people.service';
import { RunButton } from '../../shared/run-button';

/** Rows shown in Waiting before "Show N more". */
// ponytail: a name like "Global Talent Team" is an inbox, not a person. Add a flag on the person if this guesses wrong.
const TEAM = /\b(team|talent|recruiting|hiring|careers|hr|people ops)\b/i;
const LINKEDIN = 'https://www.linkedin.com';

const FIRST = 4;

/**
 * Outreach: Due now and Waiting, by the follow-up rule (Outreach artboard).
 * Open shows a person's notes and messages in place. Draft and find a person
 * start an /outreach run; Sent and Stop record the step and reload.
 */
@Component({
  selector: 'app-outreach-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, RunButton],
  templateUrl: './outreach-page.html',
})
export class OutreachPage {
  private readonly people = inject(PeopleService);

  readonly page = signal<PeoplePage | null>(null);
  readonly failed = signal(false);
  readonly all = signal(false);
  readonly open = signal<number | null>(null);
  /** The person whose Sent or Stop is in flight: a second click would record a second step. */
  readonly busy = signal<number | null>(null);
  readonly stepFailed = signal(false);
  /** The company typed for "find a person". */
  readonly company = signal('');
  readonly first = FIRST;
  readonly day = day;

  constructor() {
    this.load();
  }

  private load(): void {
    this.people.get().subscribe({
      next: (page) => this.page.set(page),
      error: () => this.failed.set(true),
    });
  }

  /**
   * Where the person's LinkedIn button goes: their profile when a public page
   * showed it, else a LinkedIn search (never a guessed URL). An inbox like
   * "Talent Team" gets the company instead.
   */
  linkedin(p: Person): { url: string; label: string } {
    const link = p.link ?? '';
    if (/linkedin\.com\/company\//.test(link)) return { url: link, label: 'Company on LinkedIn' };
    if (TEAM.test(p.name)) {
      return { url: `${LINKEDIN}/search/results/companies/?keywords=${encodeURIComponent(p.company)}`, label: 'Company on LinkedIn' };
    }
    if (/linkedin\.com\/in\//.test(link)) return { url: link, label: 'LinkedIn' };
    return {
      url: `${LINKEDIN}/search/results/people/?keywords=${encodeURIComponent(`${p.name} ${p.company}`.trim())}`,
      label: 'Find on LinkedIn',
    };
  }

  /** "draft Mei Lin at Kinda Health" or "follow-up ...", for the outreach skill. */
  draftArgs(p: Person): string {
    return `${p.draft === 'message' ? 'draft' : 'follow-up'} ${p.name} at ${p.company}`;
  }

  sent(p: Person): void {
    this.step(p, this.people.sent(p.id));
  }

  stop(p: Person): void {
    // Nothing un-stops a person, so a misclick next to Sent is asked about.
    if (confirm(`Stop outreach to ${p.name}? They won't come back to Due.`)) this.step(p, this.people.stop(p.id));
  }

  private step(p: Person, call: Observable<Person>): void {
    this.busy.set(p.id);
    this.stepFailed.set(false);
    call.subscribe({
      next: () => {
        this.busy.set(null);
        this.load();
      },
      error: () => {
        this.busy.set(null);
        this.stepFailed.set(true);
      },
    });
  }

  toggle(p: Person): void {
    this.open.update((id) => (id === p.id ? null : p.id));
  }

  /** "Connection note", "Longer message", "Follow-up"... for the history. */
  kind(kind: MessageKind): string {
    return MESSAGE_KINDS.find((k) => k.key === kind)?.label ?? kind;
  }
}
