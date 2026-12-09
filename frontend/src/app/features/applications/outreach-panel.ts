import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';

import { ApplicationsService } from '../../core/applications.service';
import {
  Application,
  Contact,
  MessageKind,
  OutreachChannel,
  OutreachMessage,
  OutreachStatus,
} from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { Icon } from '../../shared/icon';

export const OUTREACH_STATUSES: { key: OutreachStatus; label: string }[] = [
  { key: 'drafted', label: 'Drafted' },
  { key: 'sent', label: 'Sent' },
  { key: 'accepted', label: 'Accepted' },
  { key: 'replied', label: 'Replied' },
  { key: 'no_reply', label: 'No reply' },
  { key: 'closed', label: 'Closed' },
];

export const MESSAGE_KINDS: { key: MessageKind; label: string }[] = [
  { key: 'connection_note', label: 'Connection note' },
  { key: 'message', label: 'Message' },
  { key: 'email', label: 'Email' },
  { key: 'follow_up', label: 'Follow-up' },
  { key: 'reply', label: 'Their reply' },
];

const today = () => new Date().toISOString().slice(0, 10);

interface NewContact {
  name: string;
  title: string;
  channel: OutreachChannel;
  link: string;
  status: OutreachStatus;
  follow_up_on: string;
  notes: string;
}

interface Composer {
  kind: MessageKind;
  text: string;
  /** Empty means a draft. */
  sent_at: string;
}

const blankContact = (): NewContact => ({
  name: '',
  title: '',
  channel: 'linkedin',
  link: '',
  status: 'drafted',
  follow_up_on: '',
  notes: '',
});

const blankComposer = (): Composer => ({ kind: 'message', text: '', sent_at: '' });

@Component({
  selector: 'app-outreach-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  templateUrl: './outreach-panel.html',
})
export class OutreachPanel {
  private readonly api = inject(ApplicationsService);
  private readonly toast = inject(ToastService);

  readonly application = input.required<Application>();
  readonly updated = output<Application>();

  readonly statuses = OUTREACH_STATUSES;
  readonly kinds = MESSAGE_KINDS;

  readonly contacts = computed(() => this.application().outreach ?? []);
  readonly busy = signal(false);

  /** The add-a-person form: closed, or open with a first message optional. */
  readonly adding = signal(false);
  readonly form = signal<NewContact>(blankContact());
  readonly first = signal<Composer>(blankComposer());

  /** Which person's details are being edited, and which one is writing a message. */
  readonly editingId = signal<string | null>(null);
  readonly editForm = signal<NewContact>(blankContact());
  readonly composingId = signal<string | null>(null);
  readonly composer = signal<Composer>(blankComposer());
  readonly copied = signal<string | null>(null);
  /** Long messages show three lines until opened. */
  readonly opened = signal<ReadonlySet<string>>(new Set());

  readonly sentCount = computed(() => this.contacts().filter((c) => c.status !== 'drafted').length);

  initials(name: string): string {
    return name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((w) => w[0].toUpperCase())
      .join('');
  }

  statusLabel(key: OutreachStatus): string {
    return OUTREACH_STATUSES.find((s) => s.key === key)?.label ?? key;
  }

  kindLabel(key: MessageKind): string {
    return MESSAGE_KINDS.find((k) => k.key === key)?.label ?? key;
  }

  /** One colour per kind of message, so a timeline reads at a glance. */
  kindTone(m: OutreachMessage): { text: string; box: string; dot: string } {
    if (m.from_them) {
      return { text: 'text-accent', box: 'border-accent/40 bg-accent-soft/50', dot: 'bg-accent' };
    }
    switch (m.kind) {
      case 'connection_note':
        return { text: 'text-info', box: 'border-info/30 bg-info-soft/40', dot: 'bg-info' };
      case 'email':
        return { text: 'text-claude', box: 'border-claude/30 bg-claude/5', dot: 'bg-claude' };
      case 'follow_up':
        return { text: 'text-warn', box: 'border-warn/30 bg-warn-soft/40', dot: 'bg-warn' };
      case 'reply':
        return { text: 'text-accent', box: 'border-accent/40 bg-accent-soft/50', dot: 'bg-accent' };
      default:
        return { text: 'text-royal', box: 'border-royal/30 bg-royal-soft/40', dot: 'bg-royal' };
    }
  }

  /** Classes for the status chip: green once they engage, grey when it is over. */
  tone(status: OutreachStatus): string {
    switch (status) {
      case 'replied':
        return 'border-accent bg-accent-soft text-accent';
      case 'accepted':
        return 'border-info bg-info-soft text-info';
      case 'sent':
        return 'border-line-strong bg-surface text-fg';
      case 'drafted':
        return 'border-warn/50 bg-warn-soft text-warn';
      default:
        return 'border-line text-fg-subtle';
    }
  }

  /** A follow-up is due once its date arrives and nobody has answered. */
  due(c: Contact): boolean {
    return !!c.follow_up_on && (c.status === 'sent' || c.status === 'accepted') && c.follow_up_on <= today();
  }

  /** Oldest first, still-drafts last, with each message's index in the stored list. */
  timeline(c: Contact): { m: OutreachMessage; i: number }[] {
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
    this.form.set(blankContact());
    this.first.set(blankComposer());
    this.adding.set(true);
  }

  setForm(key: keyof NewContact, value: string): void {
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
    // A message with a sent date means it went out, whatever the status says.
    const status = f.status === 'drafted' && messages.some((m) => m.sent_at) ? 'sent' : f.status;
    this.busy.set(true);
    this.api
      .addContact(this.application().id, {
        name: f.name.trim(),
        title: f.title.trim(),
        channel: f.channel,
        link: f.link.trim(),
        status,
        follow_up_on: f.follow_up_on || null,
        notes: f.notes.trim(),
        messages,
      })
      .subscribe({
        next: (contact) => {
          this.commit([...this.contacts(), contact]);
          this.adding.set(false);
          this.busy.set(false);
          this.toast.ok(`${contact.name} added.`);
        },
        error: () => this.busy.set(false),
      });
  }

  // ---------- change one person ----------

  setStatus(c: Contact, status: OutreachStatus): void {
    if (c.status !== status) {
      this.save({ ...c, status });
    }
  }

  setFollowUp(c: Contact, value: string): void {
    const next = value || null;
    if (next !== c.follow_up_on) {
      this.save({ ...c, follow_up_on: next });
    }
  }

  startEdit(c: Contact): void {
    this.editForm.set({
      name: c.name,
      title: c.title,
      channel: c.channel,
      link: c.link,
      status: c.status,
      follow_up_on: c.follow_up_on ?? '',
      notes: c.notes,
    });
    this.editingId.set(c.id);
  }

  setEdit(key: keyof NewContact, value: string): void {
    this.editForm.update((f) => ({ ...f, [key]: value }));
  }

  saveEdit(c: Contact): void {
    const f = this.editForm();
    if (!f.name.trim()) {
      this.toast.error('A person needs a name.');
      return;
    }
    this.save(
      {
        ...c,
        name: f.name.trim(),
        title: f.title.trim(),
        channel: f.channel,
        link: f.link.trim(),
        status: f.status,
        follow_up_on: f.follow_up_on || null,
        notes: f.notes.trim(),
      },
      () => this.editingId.set(null),
    );
  }

  remove(c: Contact): void {
    if (!confirm(`Remove ${c.name} and the messages kept for them?`)) {
      return;
    }
    this.busy.set(true);
    this.api.deleteContact(this.application().id, c.id).subscribe({
      next: () => {
        this.commit(this.contacts().filter((x) => x.id !== c.id));
        this.busy.set(false);
      },
      error: () => this.busy.set(false),
    });
  }

  // ---------- messages ----------

  compose(c: Contact): void {
    this.composer.set(blankComposer());
    this.composingId.set(c.id);
  }

  setComposer(key: keyof Composer, value: string): void {
    this.composer.update((f) => ({ ...f, [key]: value }));
  }

  addMessage(c: Contact): void {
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
    const status: OutreachStatus =
      f.kind === 'reply' ? 'replied' : c.status === 'drafted' && message.sent_at ? 'sent' : c.status;
    this.save({ ...c, status, messages: [...c.messages, message] }, () => this.composingId.set(null));
  }

  markSent(c: Contact, index: number): void {
    const messages = c.messages.map((m, i) => (i === index ? { ...m, sent_at: today() } : m));
    this.save({ ...c, status: c.status === 'drafted' ? 'sent' : c.status, messages });
  }

  removeMessage(c: Contact, index: number): void {
    this.save({ ...c, messages: c.messages.filter((_, i) => i !== index) });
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

  private save(next: Contact, done?: () => void): void {
    this.busy.set(true);
    this.api.saveContact(this.application().id, next).subscribe({
      next: (saved) => {
        this.commit(this.contacts().map((c) => (c.id === saved.id ? saved : c)));
        this.busy.set(false);
        done?.();
      },
      error: () => this.busy.set(false),
    });
  }

  private commit(outreach: Contact[]): void {
    this.updated.emit({ ...this.application(), outreach });
  }
}
