import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal } from '@angular/core';
import { Observable } from 'rxjs';

import {
  Application,
  MESSAGE_KINDS,
  MessageKind,
  OutreachChannel,
  OutreachMessage,
} from '../../core/models';
import { PeopleService, Person, PersonIn } from '../../core/people.service';
import { ToastService } from '../../core/toast.service';
import { Icon } from '../../shared/icon';

const today = () => new Date().toISOString().slice(0, 10);

/** The person's dates, oldest step first, as the panel shows them (read-only). */
const STEPS: { key: keyof Person; label: string }[] = [
  { key: 'sent_on', label: 'Sent' },
  { key: 'accepted_on', label: 'Accepted' },
  { key: 'messaged_on', label: 'Longer message' },
  { key: 'followed_up_on', label: 'Followed up' },
  { key: 'replied_on', label: 'Replied' },
  { key: 'stopped_on', label: 'Stopped' },
];

interface NewPerson {
  name: string;
  title: string;
  channel: OutreachChannel;
  link: string;
  follow_up_due: string;
  notes: string;
}

interface Composer {
  kind: MessageKind;
  text: string;
  /** Empty means a draft. */
  sent_at: string;
}

const blankPerson = (): NewPerson => ({
  name: '',
  title: '',
  channel: 'linkedin',
  link: '',
  follow_up_due: '',
  notes: '',
});

const blankComposer = (): Composer => ({ kind: 'message', text: '', sent_at: '' });

/** What the panel writes back: the person's own fields, never their dates. */
const own = (p: Person): PersonIn => ({
  name: p.name,
  title: p.title,
  channel: p.channel,
  link: p.link,
  notes: p.notes,
  follow_up_due: p.follow_up_due,
  messages: p.messages,
});

/**
 * An application's people, from the person table (backend/app/outreach.py), so
 * a person added here shows on Outreach and the reverse. Dates move only by
 * Sent and Stop, as on the Outreach page.
 */
@Component({
  selector: 'app-outreach-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  templateUrl: './outreach-panel.html',
})
export class OutreachPanel {
  private readonly api = inject(PeopleService);
  private readonly toast = inject(ToastService);

  readonly application = input.required<Application>();

  readonly kinds = MESSAGE_KINDS;
  readonly steps = STEPS;

  readonly contacts = signal<Person[]>([]);
  readonly loadFailed = signal(false);
  readonly busy = signal(false);
  readonly stepFailed = signal(false);

  /** The add-a-person form: closed, or open with a first message optional. */
  readonly adding = signal(false);
  readonly form = signal<NewPerson>(blankPerson());
  readonly first = signal<Composer>(blankComposer());

  /** Which person's details are being edited, and which one is writing a message. */
  readonly editingId = signal<number | null>(null);
  readonly editForm = signal<NewPerson>(blankPerson());
  readonly composingId = signal<number | null>(null);
  readonly composer = signal<Composer>(blankComposer());
  readonly copied = signal<string | null>(null);
  /** Long messages show three lines until opened. */
  readonly opened = signal<ReadonlySet<string>>(new Set());

  /** Reload only when the posting changes, not when its other cards save. */
  private readonly applicationId = computed(() => this.application().id);

  constructor() {
    effect(() => this.load(this.applicationId()));
  }

  private load(id: number): void {
    this.adding.set(false);
    this.editingId.set(null);
    this.composingId.set(null);
    this.api.forApplication(id).subscribe({
      next: (people) => {
        if (id !== this.applicationId()) return; // a slow answer for the posting just left
        this.contacts.set(people);
        this.loadFailed.set(false);
      },
      error: () => this.loadFailed.set(true),
    });
  }

  /** The dates this person has, in step order. */
  dates(p: Person): { label: string; on: string }[] {
    return STEPS.filter((s) => p[s.key]).map((s) => ({ label: s.label, on: p[s.key] as string }));
  }

  /** Nothing is left to send once they are stopped, replied or followed up (people.record_sent). */
  canSend(p: Person): boolean {
    return !p.stopped_on && !p.replied_on && !p.followed_up_on;
  }

  initials(name: string): string {
    return name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((w) => w[0].toUpperCase())
      .join('');
  }

  kindLabel(key: MessageKind): string {
    return MESSAGE_KINDS.find((k) => k.key === key)?.label ?? key;
  }

  /** One colour per kind of message, so a timeline reads at a glance. */
  kindTone(m: OutreachMessage): { text: string; box: string; dot: string } {
    if (m.from_them) {
      return { text: 'text-ok', box: 'border-ok/40 bg-ok-soft/50', dot: 'bg-ok' };
    }
    switch (m.kind) {
      case 'connection_note':
        return { text: 'text-info', box: 'border-info/30 bg-info-soft/40', dot: 'bg-info' };
      case 'email':
        return { text: 'text-claude', box: 'border-claude/30 bg-claude/5', dot: 'bg-claude' };
      case 'follow_up':
        return { text: 'text-warn', box: 'border-warn/30 bg-warn-soft/40', dot: 'bg-warn' };
      case 'reply':
        return { text: 'text-ok', box: 'border-ok/40 bg-ok-soft/50', dot: 'bg-ok' };
      default:
        return { text: 'text-fg-muted', box: 'border-line bg-surface/60', dot: 'bg-fg-subtle' };
    }
  }

  /** Classes for the status chip: green once they engage, grey when it is over. */
  tone(status: Person['status']): string {
    switch (status) {
      case 'replied':
        return 'border-ok bg-ok-soft text-ok';
      case 'accepted':
      case 'messaged':
        return 'border-info bg-info-soft text-info';
      case 'sent':
      case 'followed_up':
        return 'border-line-strong bg-surface text-fg';
      case 'not_sent':
        return 'border-warn/50 bg-warn-soft text-warn';
      default:
        return 'border-line text-fg-subtle';
    }
  }

  /** Oldest first, still-drafts last, with each message's index in the stored list. */
  timeline(c: Person): { m: OutreachMessage; i: number }[] {
    return c.messages
      .map((m, i) => ({ m, i }))
      .sort((a, b) => {
        if (!a.m.sent_at || !b.m.sent_at) {
          return a.m.sent_at ? -1 : b.m.sent_at ? 1 : a.i - b.i;
        }
        return a.m.sent_at.localeCompare(b.m.sent_at) || a.i - b.i;
      });
  }

  isLong(text: string): boolean {
    return text.length > 220 || text.split('\n').length > 3;
  }

  open_(key: string): boolean {
    return this.opened().has(key);
  }

  toggle(key: string): void {
    this.opened.update((s) => {
      const next = new Set(s);
      next.has(key) ? next.delete(key) : next.add(key);
      return next;
    });
  }

  day(iso: string): string {
    const d = new Date(iso.length === 10 ? `${iso}T12:00:00` : iso);
    return d.toLocaleDateString('en-CA', { month: 'short', day: 'numeric' });
  }

  isLink(text: string): boolean {
    return /^https?:\/\//.test(text);
  }

  // ---------- add a person ----------

  open(): void {
    this.form.set(blankPerson());
    this.first.set(blankComposer());
    this.adding.set(true);
  }

  setForm(key: keyof NewPerson, value: string): void {
    this.form.update((f) => ({ ...f, [key]: value }));
  }

  setFirst(key: keyof Composer, value: string): void {
    this.first.update((f) => ({ ...f, [key]: value }));
  }

  create(): void {
    const f = this.form();
    const first = this.first();
    if (!f.name.trim()) {
      this.toast.error('Add the person’s name first.');
      return;
    }
    const messages: OutreachMessage[] = first.text.trim()
      ? [{ kind: first.kind, text: first.text.trim(), sent_at: first.sent_at || null, from_them: first.kind === 'reply' }]
      : [];
    this.busy.set(true);
    this.api.add(this.application().id, { ...this.fields(f), messages }).subscribe({
      next: (person) => {
        this.contacts.update((list) => [...list, person]);
        this.adding.set(false);
        this.busy.set(false);
        this.toast.ok(`${person.name} added.`);
      },
      error: () => this.busy.set(false),
    });
  }

  // ---------- change one person ----------

  setFollowUp(c: Person, value: string): void {
    const next = value || null;
    if (next !== c.follow_up_due) {
      this.save(c, { follow_up_due: next });
    }
  }

  startEdit(c: Person): void {
    this.editForm.set({
      name: c.name,
      title: c.title,
      channel: c.channel,
      link: c.link,
      follow_up_due: c.follow_up_due ?? '',
      notes: c.notes,
    });
    this.editingId.set(c.id);
  }

  setEdit(key: keyof NewPerson, value: string): void {
    this.editForm.update((f) => ({ ...f, [key]: value }));
  }

  saveEdit(c: Person): void {
    const f = this.editForm();
    if (!f.name.trim()) {
      this.toast.error('A person needs a name.');
      return;
    }
    this.save(c, this.fields(f), () => this.editingId.set(null));
  }

  remove(c: Person): void {
    if (!confirm(`Remove ${c.name} and the messages kept for them?`)) {
      return;
    }
    this.busy.set(true);
    this.api.remove(c.id).subscribe({
      next: () => {
        this.contacts.update((list) => list.filter((x) => x.id !== c.id));
        this.busy.set(false);
      },
      error: () => this.busy.set(false),
    });
  }

  // ---------- Sent and Stop (as on the Outreach page) ----------

  sent(c: Person): void {
    this.step(this.api.sent(c.id));
  }

  stop(c: Person): void {
    // Nothing un-stops a person, so a misclick next to Sent is asked about.
    if (confirm(`Stop outreach to ${c.name}? They won't come back to Due.`)) this.step(this.api.stop(c.id));
  }

  private step(call: Observable<Person>): void {
    // Blocks a second click (a second step) and any save, which would write back the old follow-up date.
    this.busy.set(true);
    this.stepFailed.set(false);
    call.subscribe({
      next: (saved) => {
        this.busy.set(false);
        this.replace(saved);
      },
      error: () => {
        this.busy.set(false);
        this.stepFailed.set(true);
      },
    });
  }

  // ---------- messages ----------

  compose(c: Person): void {
    this.composer.set(blankComposer());
    this.composingId.set(c.id);
  }

  setComposer(key: keyof Composer, value: string): void {
    this.composer.update((f) => ({ ...f, [key]: value }));
  }

  addMessage(c: Person): void {
    const f = this.composer();
    if (!f.text.trim()) {
      return;
    }
    const message: OutreachMessage = {
      kind: f.kind,
      text: f.text.trim(),
      sent_at: f.sent_at || null,
      from_them: f.kind === 'reply',
    };
    this.save(c, { messages: [...c.messages, message] }, () => this.composingId.set(null));
  }

  markSent(c: Person, index: number): void {
    this.save(c, { messages: c.messages.map((m, i) => (i === index ? { ...m, sent_at: today() } : m)) });
  }

  removeMessage(c: Person, index: number): void {
    this.save(c, { messages: c.messages.filter((_, i) => i !== index) });
  }

  copy(key: string, text: string): void {
    navigator.clipboard.writeText(text).then(
      () => {
        this.copied.set(key);
        setTimeout(() => this.copied.set(null), 1800);
      },
      () => this.toast.error('Could not reach the clipboard.'),
    );
  }

  private fields(f: NewPerson): Omit<PersonIn, 'messages'> {
    return {
      name: f.name.trim(),
      title: f.title.trim(),
      channel: f.channel,
      link: f.link.trim(),
      follow_up_due: f.follow_up_due || null,
      notes: f.notes.trim(),
    };
  }

  private save(c: Person, change: Partial<PersonIn>, done?: () => void): void {
    this.busy.set(true);
    this.api.save(c.id, { ...own(c), ...change }).subscribe({
      next: (saved) => {
        this.replace(saved);
        this.busy.set(false);
        done?.();
      },
      error: () => this.busy.set(false),
    });
  }

  private replace(saved: Person): void {
    this.contacts.update((list) => list.map((x) => (x.id === saved.id ? saved : x)));
  }
}
