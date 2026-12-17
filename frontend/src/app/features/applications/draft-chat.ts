import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  OnInit,
  afterRenderEffect,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { ApplicationsService } from '../../core/applications.service';
import { MailItem, SkillRun } from '../../core/models';
import { RunsService } from '../../core/runs.service';
import { ToastService } from '../../core/toast.service';

const POLL_MS = 2000;

/** answer-writer's text: the reply above a line that is exactly `---`, missing facts below it. */
export function splitDraft(text: string | null): { reply: string; missing: string } {
  const [reply, ...rest] = (text ?? '').split(/^---[ \t]*$/m);
  return { reply: reply.trim(), missing: rest.join('---').trim() };
}

/**
 * The draft chat popover on an email row: the current draft on top, the chat
 * below. The first open with no draft starts /answer-writer; each message
 * continues that Claude conversation. Stays mounted once opened (hidden when
 * closed), so a turn still running keeps polling and updates the row.
 */
@Component({
  selector: 'app-draft-chat',
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './draft-chat.html',
})
export class DraftChat implements OnInit {
  private readonly api = inject(ApplicationsService);
  private readonly runs = inject(RunsService);
  private readonly toast = inject(ToastService);

  readonly mail = input.required<MailItem>();
  /** Shown: focus moves into the popover. */
  readonly open = input(false);
  readonly changed = output<MailItem>();
  readonly closed = output<void>();

  readonly message = signal('');
  /** This session's messages only; the conversation itself lives in Claude. */
  readonly sent = signal<string[]>([]);
  readonly run = signal<SkillRun | null>(null);
  readonly running = computed(() => this.run()?.status === 'running');
  readonly parts = computed(() => splitDraft(this.mail().draft));
  private timer?: ReturnType<typeof setTimeout>;
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');
  private readonly closeButton = viewChild.required<ElementRef<HTMLButtonElement>>('close');

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    afterRenderEffect(() => {
      if (!this.open()) return;
      const field = this.field().nativeElement;
      (field.disabled ? this.closeButton().nativeElement : field).focus();
    });
  }

  ngOnInit(): void {
    // A run still going (started before a tab switch or reload) is rejoined,
    // not started again. Nothing drafts until this click; a draft just opens.
    const id = this.mail().draft_run;
    if (!id) return this.startIfEmpty();
    this.runs.get(id).subscribe({
      next: (run) => {
        if (run.status !== 'running') return this.startIfEmpty();
        this.run.set(run);
        this.poll(run.id);
      },
      error: () => this.startIfEmpty(),
    });
  }

  private startIfEmpty(): void {
    if (!this.mail().draft) this.send();
  }

  /** No message (or `fresh`): a first draft. A message: the next turn of the same conversation. */
  send(fresh = false): void {
    const message = this.mail().draft_session && !fresh ? this.message().trim() : '';
    if (this.running() || (this.mail().draft_session && !fresh && !message)) return;
    this.api.draftReply(this.mail().id, message).subscribe((run) => {
      if (message) this.sent.update((all) => [...all, message]);
      this.message.set('');
      this.run.set(run);
      this.runs.refresh();
      this.poll(run.id);
    });
  }

  private poll(id: number): void {
    this.timer = setTimeout(
      () =>
        this.runs.get(id).subscribe({
          next: (run) => {
            this.run.set(run);
            if (run.status === 'running') return this.poll(id);
            if (run.status === 'failed') this.toast.error(run.error || '/answer-writer failed.');
            this.api.getMail(this.mail().id).subscribe((row) => this.changed.emit(row));
          },
          // A blip mid-run: keep following it. A 401 means signed out: stop.
          error: (err: HttpErrorResponse) => err.status !== 401 && this.poll(id),
        }),
      POLL_MS,
    );
  }

  use(): void {
    this.api.useDraft(this.mail().id).subscribe((row) => {
      this.changed.emit(row);
      this.closed.emit();
    });
  }
}
