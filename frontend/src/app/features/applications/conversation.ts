import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { catchError, of, switchMap } from 'rxjs';

import { ApplicationsService } from '../../core/applications.service';
import { GmailService } from '../../core/gmail.service';
import { RunsService } from '../../core/runs.service';
import { Application, MAIL_KIND_LABELS, MailItem, MailKind, MailMessage, MailThread } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { Icon } from '../../shared/icon';
import { DraftChat, splitDraft } from './draft-chat';

/** A message longer than this folds behind Show more; matches line-clamp-8 in the template. */
const FOLD_LINES = 8;
const FOLD_CHARS = 640;

const TIME = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const DAY = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric' });
// Mail from another year says which.
const OLD_TIME = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const OLD_DAY = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric' });
const thisYear = (d: Date) => d.getFullYear() === new Date().getFullYear();

/**
 * The application's mail as a chat: one block per Gmail thread, their
 * messages left, Shehzar's right, each showing only what it added. The thread
 * waiting on him ends with Draft reply and the send buttons.
 */
@Component({
  selector: 'app-conversation',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, DraftChat],
  // Escape or a click outside closes the draft chat popover and the kind menu.
  host: {
    '(document:keydown.escape)': 'escape()',
    '(document:click)': 'outside($event)',
  },
  templateUrl: './conversation.html',
})
export class Conversation {
  private readonly api = inject(ApplicationsService);
  private readonly toast = inject(ToastService);
  private readonly gmail = inject(GmailService);
  private readonly runs = inject(RunsService);

  readonly application = input.required<Application>();
  /** A status save is in flight on the page. */
  readonly saving = input(false);
  readonly rejected = output<void>();

  readonly kindLabels = MAIL_KIND_LABELS;
  readonly kindOptions = Object.entries(MAIL_KIND_LABELS) as [MailKind, string][];

  readonly threads = signal<MailThread[]>([]);
  readonly count = computed(() => this.threads().reduce((n, t) => n + t.messages.length, 0));
  /** Thread ids shown open. Starts with one: the newest waiting on a reply, else the newest. */
  readonly open = signal<ReadonlySet<string>>(new Set());
  /** Open threads showing every message, not only the latest. */
  readonly earlier = signal<ReadonlySet<string>>(new Set());

  /** Where it stands, from the newest thread waiting on him, else the newest thread. */
  readonly status = computed(() => {
    const all = this.threads();
    const t = all.find((x) => this.replyTo(x)) ?? all[0];
    if (!t) return null;
    const m = this.last(t);
    const who = m.from_name || m.from_address;
    if (this.replyTo(t)) return { yours: true, text: `Your turn: reply to ${who}, ${this.day(m.received)}` };
    if (m.from_me) return { yours: false, text: `You wrote last, ${this.day(m.received)}. Waiting on them.` };
    return { yours: false, text: `Last from ${who}, ${this.day(m.received)}` };
  });
  /** Long messages the user unfolded. */
  readonly unfolded = signal<ReadonlySet<number>>(new Set());

  /** Bumped to fetch the threads again (a kind change can move needs-reply). */
  private readonly reload = signal(0);
  /** The message whose Change kind menu is open. */
  readonly kindMenu = signal<number | null>(null);

  constructor() {
    toObservable(computed(() => [this.application().id, this.reload()] as const))
      // The interceptor shows the error; the card stays empty rather than stale.
      .pipe(switchMap(([id]) => this.api.threads(id).pipe(catchError(() => of([] as MailThread[])))))
      .subscribe((threads) => {
        this.threads.set(threads);
        // Threads opened by hand stay open across a reload.
        const start = threads.find((t) => this.replyTo(t)) ?? threads[0];
        if (start) this.open.update((was) => new Set(was).add(start.thread_id));
      });
  }

  last(thread: MailThread): MailMessage {
    return thread.messages[thread.messages.length - 1];
  }

  /** The newest message that isn't his: its kind labels the thread. */
  newestTheirs(thread: MailThread): MailMessage | undefined {
    return [...thread.messages].reverse().find((m) => !m.from_me);
  }

  /** The thread's last message is theirs and waits on him, has a draft not yet
   *  used, or a LinkedIn draft he marked sent. A used draft answered by mail
   *  he sent (in this thread or as a new email) drops out. */
  replyTo(thread: MailThread): MailMessage | null {
    const m = this.last(thread);
    return !m.from_me && (m.needs_reply || (m.draft && (!m.draft_used_at || m.marked_sent_at))) ? m : null;
  }

  kindLabel(m: MailItem): string {
    return m.kind ? this.kindLabels[m.kind] : 'Unsorted';
  }

  toggle(thread: MailThread): void {
    this.open.update((all) => {
      const next = new Set(all);
      if (!next.delete(thread.thread_id)) next.add(thread.thread_id);
      return next;
    });
  }

  /** A folded-open thread shows its latest message; Show earlier brings the rest. */
  visible(thread: MailThread): MailMessage[] {
    return this.earlier().has(thread.thread_id) ? thread.messages : [this.last(thread)];
  }

  showEarlier(thread: MailThread): void {
    this.earlier.update((all) => new Set(all).add(thread.thread_id));
  }

  /** First line of what a message added, for a closed thread's header. */
  preview(m: MailMessage): string {
    return m.text.split('\n').find((line) => line.trim())?.trim() ?? '';
  }

  long(m: MailMessage): boolean {
    return m.text.split('\n').length > FOLD_LINES || m.text.length > FOLD_CHARS;
  }

  unfold(m: MailMessage): void {
    this.unfolded.update((all) => new Set(all).add(m.id));
  }

  time(iso: string): string {
    const d = new Date(iso);
    return (thisYear(d) ? TIME : OLD_TIME).format(d);
  }

  day(iso: string): string {
    const d = new Date(iso);
    return (thisYear(d) ? DAY : OLD_DAY).format(d);
  }

  /** Its answer-writer run is still going, popover open or not. */
  writing(m: MailItem): boolean {
    return !!m.draft_run && this.runs.running().some((run) => run.id === m.draft_run);
  }

  draftText(m: MailItem): string {
    return splitDraft(m.draft).reply;
  }

  /** A row the server changed: keep its body and new text. */
  replaceMail(changed: MailItem): void {
    this.threads.update((all) =>
      all.map((t) => ({ ...t, messages: t.messages.map((m) => (m.id === changed.id ? { ...m, ...changed } : m)) })),
    );
  }

  /** The email whose draft chat is open, and every one opened so far: a chat
   *  stays mounted (hidden) so a turn still running finishes and updates its row. */
  readonly drafting = signal<number | null>(null);
  readonly chats = signal<ReadonlySet<number>>(new Set());
  private trigger?: HTMLElement;

  openDraft(mail: MailItem, trigger: HTMLElement): void {
    if (this.drafting() === mail.id) return this.drafting.set(null);
    this.trigger = trigger;
    this.chats.update((open) => new Set(open).add(mail.id));
    this.drafting.set(mail.id);
  }

  /** Escape or Close: focus goes back to the Draft reply button. */
  closeDraft(): void {
    if (this.drafting() === null) return;
    this.drafting.set(null);
    this.trigger?.focus();
  }

  escape(): void {
    this.kindMenu.set(null);
    this.closeDraft();
  }

  outside(event: Event): void {
    const target = event.target as Element | null;
    if (!target?.closest?.('[data-draft]')) this.drafting.set(null);
    if (!target?.closest?.('[data-kind-menu]')) this.kindMenu.set(null);
  }

  toggleKindMenu(m: MailItem): void {
    this.kindMenu.update((open) => (open === m.id ? null : m.id));
  }

  /** Hired never sends: these open Gmail or LinkedIn with the reply ready to paste. */
  openGmail(mail: MailItem): void {
    window.open(`${this.gmailUrl()}#all/${encodeURIComponent(mail.thread_id)}`, '_blank', 'noopener');
    this.copyReply(mail);
  }

  openCompose(mail: MailItem): void {
    const subject = /^re:/i.test(mail.subject.trim()) ? mail.subject.trim() : `Re: ${mail.subject.trim()}`;
    const query = new URLSearchParams({ view: 'cm', fs: '1', to: mail.from_address, su: subject, body: this.draftText(mail) });
    // URLSearchParams writes spaces as +, which Gmail would keep; %20 it is.
    window.open(`${this.gmailUrl()}&${query.toString().replace(/\+/g, '%20')}`, '_blank', 'noopener');
  }

  /** The synced account, not whichever Google account the browser has first. */
  private gmailUrl(): string {
    return `https://mail.google.com/mail/?authuser=${encodeURIComponent(this.gmail.latest()?.email ?? '0')}`;
  }

  openLinkedIn(mail: MailItem): void {
    window.open(mail.linkedin_url, '_blank', 'noopener');
    this.copyReply(mail);
  }

  copyReply(mail: MailItem): void {
    navigator.clipboard.writeText(this.draftText(mail)).then(
      () => this.toast.ok('Reply copied. Paste it in and send it yourself.'),
      () => this.toast.error('Could not reach the clipboard.'),
    );
  }

  markSent(mail: MailItem): void {
    this.api.markSent(mail.id).subscribe((changed) => this.replaceMail(changed));
  }

  changeKind(mail: MailItem, kind: MailKind): void {
    this.kindMenu.set(null);
    if (kind === mail.kind) return;
    // The interceptor shows any error; the kind stays as saved. A new kind can
    // move needs-reply in the thread, so the threads come again.
    this.api.changeKind(mail.id, kind).subscribe(() => this.reload.update((n) => n + 1));
  }
}
