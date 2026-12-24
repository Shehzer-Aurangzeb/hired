import { ChangeDetectionStrategy, Component, computed, inject, signal, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';

import { ApplicationsService } from '../../core/applications.service';
import { syncedAgo } from '../../core/dates';
import { GmailService } from '../../core/gmail.service';
import { MailItem } from '../../core/models';
import { PeopleService } from '../../core/people.service';
import { ReplyService, splitDraft } from '../../core/reply.service';
import { RunsService } from '../../core/runs.service';
import { ToastService } from '../../core/toast.service';
import { BoardTone, QueueRow, TodayQueue, TodayService } from '../../core/today.service';
import { Icon } from '../../shared/icon';
import { RunButton } from '../../shared/run-button';
import { DraftChat } from '../applications/draft-chat';
import { PostingDrawer } from './posting-drawer';

const HEADER_DAY = new Intl.DateTimeFormat('en', { weekday: 'short', month: 'short', day: 'numeric' });
/** YYYY-MM-DD as a local date, not UTC midnight. */
const local = (day: string) => new Date(`${day}T00:00`);
const WEEKDAY = new Intl.DateTimeFormat('en', { weekday: 'short' });
const MONTH_DAY = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric' });
const DAY_MS = 86_400_000;
const STAMP = new Intl.DateTimeFormat('en', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const TONES: Record<BoardTone, string> = {
  hot: 'bg-accent-soft text-accent-fg',
  info: 'bg-info-soft text-info',
  ok: 'bg-ok-soft text-ok',
  wait: 'bg-surface text-fg-muted',
  no: 'bg-danger-soft text-danger',
};

/**
 * Today as a status page: what is in motion with companies, what waits on a
 * reply, who to message, applications nobody was contacted for, each pull request, and counts for the backlog that lives on other
 * pages. A reply row opens inline to the email, then its draft, with the
 * conversation card's send actions and the feature 05 draft chat.
 */
@Component({
  selector: 'app-today-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DraftChat, Icon, PostingDrawer, RouterLink, RunButton],
  host: {
    '(document:keydown.escape)': 'escape()',
    '(document:click)': 'outside($event)',
  },
  templateUrl: './today-page.html',
})
export class TodayPage {
  private readonly today = inject(TodayService);
  private readonly api = inject(ApplicationsService);
  private readonly runs = inject(RunsService);
  private readonly toast = inject(ToastService);
  private readonly gmail = inject(GmailService);
  private readonly people = inject(PeopleService);
  readonly send = inject(ReplyService);

  readonly queue = signal<TodayQueue | null>(null);
  /** The one reply row shown open, its email, and the draft chat on it. */
  readonly open = signal<string | null>(null);
  readonly mail = signal<MailItem | null>(null);
  readonly chatMounted = signal(false);
  readonly chatOpen = signal(false);
  readonly failed = signal(false);
  /** A Done or Dismiss that did not save. */
  readonly markFailed = signal(false);
  readonly syncing = signal(false);
  /** The sync's own error, when Sync now failed. */
  readonly syncNote = signal('');
  readonly sweeping = signal(false);
  readonly clearing = signal(false);
  /** Run all starts the same three as the backend's sweep. */
  readonly sweepSkills = ['job-search', 'oss-picks', 'hackathons'];
  readonly tones = TONES;
  /** Applied, nobody contacted: the last 14 days at fit 7 or more, or everything. */
  readonly showOlder = signal(false);
  readonly uncontacted = computed(() => (this.queue()?.board.uncontacted ?? []).filter((r) => this.showOlder() || !r.older));
  readonly olderCount = computed(() => (this.queue()?.board.uncontacted ?? []).filter((r) => r.older).length);
  /** The first day a reminder can have, YYYY-MM-DD. */
  readonly tomorrow = computed(() => {
    const day = local(this.queue()!.day);
    day.setDate(day.getDate() + 1);
    return day.toLocaleDateString('en-CA');
  });
  /** The button that opened the chat, focused again when Escape closes it. */
  private trigger: HTMLElement | null = null;
  private readonly chat = viewChild(DraftChat);

  /** Null when Gmail is not connected (or its status is unknown, as in demo): the header says Connect in Settings. */
  // ponytail: "N min ago" is worked out on each queue load and does not tick; add a minute signal if a page left open matters.
  readonly synced = computed(() => {
    const at = this.queue()?.header.synced_at;
    if (at) return `Inbox synced ${syncedAgo(at)}`;
    return this.gmail.latest()?.connected ? 'Inbox not synced yet' : null;
  });
  /** Applications today for the bar, capped at the goal so the progressbar's value stays in range. */
  readonly applied = computed(() => {
    const h = this.queue()?.header;
    return h ? Math.min(h.applied_today, h.goal) : 0;
  });
  readonly date = computed(() => (this.queue() ? HEADER_DAY.format(local(this.queue()!.day)).toUpperCase() : ''));
  readonly draft = computed(() => splitDraft(this.mail()?.draft ?? null));

  constructor() {
    this.load();
  }

  load(): void {
    this.today.get().subscribe({
      next: (q) => {
        this.failed.set(false);
        this.markFailed.set(false);
        this.queue.set(q);
      },
      error: () => this.failed.set(true),
    });
  }

  /** The existing Gmail sync (it sorts too), then the queue again. A 409 or 503 toasts. */
  sync(): void {
    this.syncing.set(true);
    this.syncNote.set('');
    this.gmail.sync().subscribe({
      next: (status) => {
        this.syncing.set(false);
        // Not connected shows in the header itself: synced() reads the status this call kept.
        if (status.connected && status.last_error) this.syncNote.set(status.last_error);
        this.load();
        this.today.changed.next();
      },
      error: () => this.syncing.set(false),
    });
  }

  /** Starts the three sweep skills; a toast names any skipped one. A 503 toasts through the interceptor. */
  sweep(): void {
    this.sweeping.set(true);
    this.today.sweep().subscribe({
      next: ({ skipped }) => {
        this.sweeping.set(false);
        if (skipped.length) this.toast.ok(`Skipped ${skipped.map((s) => `/${s.skill} (${s.reason})`).join(', ')}`);
        this.runs.refresh();
      },
      // A later skill can fail after an earlier one started, so show whatever did.
      error: () => {
        this.sweeping.set(false);
        this.runs.refresh();
      },
    });
  }

  /** "from Tue" for this week; a date from 7 days back, where the weekday would read as today's. */
  from(row: QueueRow): string {
    const since = local(row.since);
    const days = Math.round((local(this.queue()!.day).getTime() - since.getTime()) / DAY_MS);
    return `from ${(days < 7 ? WEEKDAY : MONTH_DAY).format(since)}`;
  }

  dismiss(row: QueueRow): void {
    if (this.open() === row.key) this.toggle(row);
    this.dismissKey(row.key);
  }

  /** Hides a board item for good; new news on it comes back under a new key. */
  dismissKey(key: string): void {
    this.today.mark(key, 'dismissed').subscribe({ next: () => this.marked(), error: () => this.markFailed.set(true) });
  }

  /** Remind me: the person leaves Today and comes back on the date. */
  remind(row: QueueRow, on: string): void {
    // A date typed by hand can pass through years like 0002, and skips the input's min.
    if (on < this.tomorrow()) return;
    this.people.remind(row.person_id!, on).subscribe({
      next: () => {
        this.toast.ok(`Back on Today on ${MONTH_DAY.format(local(on))}.`);
        this.marked();
      },
      error: () => {
        /* the error interceptor already shows a toast */
      },
    });
  }

  appliedOn(day: string | null): string {
    return day ? `applied ${MONTH_DAY.format(local(day))}` : 'no applied date';
  }

  /** Dismisses rejections, closed processes, merged PRs and tracker mail at once. */
  clear(): void {
    this.clearing.set(true);
    this.today.clear().subscribe({
      next: ({ cleared }) => {
        this.clearing.set(false);
        this.toast.ok(cleared ? `Cleared ${cleared} old ${cleared === 1 ? 'item' : 'items'}` : 'Nothing old to clear');
        this.marked();
      },
      error: () => this.clearing.set(false),
    });
  }

  when(iso: string): string {
    return STAMP.format(new Date(iso));
  }

  private marked(): void {
    this.load();
    this.today.changed.next();
  }

  /** Opens a reply row to its email and draft; another open row closes. */
  toggle(row: QueueRow): void {
    if (row.action.type !== 'reply') return;
    // Unmounting the chat stops its polling, so reload to pick up a draft still being written.
    if (this.chatMounted()) this.load();
    this.chatOpen.set(false);
    this.chatMounted.set(false);
    this.mail.set(null);
    if (this.open() === row.key) return this.open.set(null);
    this.open.set(row.key);
    this.api.getMail(row.action.mail_id).subscribe({
      next: (m) => this.open() === row.key && this.mail.set(m),
      error: () => this.open() === row.key && this.open.set(null),
    });
  }

  /** Draft reply and Edit: the feature 05 chat. With no draft it starts /answer-writer itself. */
  edit(trigger?: HTMLElement): void {
    if (trigger) this.trigger = trigger;
    this.chatMounted.set(true);
    this.chatOpen.set(true);
  }

  /** A fresh first draft. A chat already open does it; else start one and let the chat rejoin the run. */
  redraft(mail: MailItem): void {
    const chat = this.chat();
    if (chat) {
      chat.send(true);
      return this.chatOpen.set(true);
    }
    this.api.draftReply(mail.id).subscribe((run) => {
      this.runs.refresh();
      this.mail.set({ ...mail, draft_run: run.id });
      this.edit();
    });
  }

  /** Opens Gmail or LinkedIn at once (a popup must follow the click), then records the draft as used. */
  sendReply(mail: MailItem): void {
    if (mail.kind === 'linkedin_message') this.send.openLinkedIn(mail);
    else this.send.openGmail(mail);
    if (!mail.draft_used_at) this.api.useDraft(mail.id).subscribe((m) => this.mail.set(m));
  }

  markSent(mail: MailItem): void {
    this.api.markSent(mail.id).subscribe(() => {
      this.open.set(null);
      this.marked();
    });
  }

  changed(mail: MailItem): void {
    this.mail.set(mail);
    // A new draft changes the row's action label.
    this.load();
  }

  escape(): void {
    if (!this.chatOpen()) return;
    this.chatOpen.set(false);
    this.trigger?.focus();
  }

  outside(event: Event): void {
    const target = event.target as Element | null;
    if (!target?.closest?.('[data-draft]')) this.chatOpen.set(false);
  }
}
