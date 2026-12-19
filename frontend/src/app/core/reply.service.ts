import { Injectable, inject } from '@angular/core';

import { GmailService } from './gmail.service';
import { MailItem } from './models';
import { ToastService } from './toast.service';

/** answer-writer's text: the reply above a line that is exactly `---`, missing facts below it. */
export function splitDraft(text: string | null): { reply: string; missing: string } {
  const [reply, ...rest] = (text ?? '').split(/^---[ \t]*$/m);
  return { reply: reply.trim(), missing: rest.join('---').trim() };
}

/**
 * The send actions for a drafted reply, shared by the conversation card and
 * Today. Hired never sends: these open Gmail or LinkedIn with the reply ready to paste.
 */
@Injectable({ providedIn: 'root' })
export class ReplyService {
  private readonly gmail = inject(GmailService);
  private readonly toast = inject(ToastService);

  openGmail(mail: MailItem): void {
    window.open(this.threadUrl(mail.thread_id), '_blank', 'noopener');
    this.copyReply(mail);
  }

  openCompose(mail: MailItem): void {
    const subject = /^re:/i.test(mail.subject.trim()) ? mail.subject.trim() : `Re: ${mail.subject.trim()}`;
    const query = new URLSearchParams({ view: 'cm', fs: '1', to: mail.from_address, su: subject, body: splitDraft(mail.draft).reply });
    // URLSearchParams writes spaces as +, which Gmail would keep; %20 it is.
    window.open(`${this.gmailUrl()}&${query.toString().replace(/\+/g, '%20')}`, '_blank', 'noopener');
  }

  /** LinkedIn when the email carries the conversation link, else only the copy. */
  openLinkedIn(mail: MailItem): void {
    if (mail.linkedin_url) window.open(mail.linkedin_url, '_blank', 'noopener');
    this.copyReply(mail);
  }

  copyReply(mail: MailItem): void {
    navigator.clipboard.writeText(splitDraft(mail.draft).reply).then(
      () => this.toast.ok('Reply copied. Paste it in and send it yourself.'),
      () => this.toast.error('Could not reach the clipboard.'),
    );
  }

  /** The Gmail thread in the connected account: the one URL builder for Open in Gmail. */
  threadUrl(threadId: string): string {
    return `${this.gmailUrl()}#all/${encodeURIComponent(threadId)}`;
  }

  /** The synced account, not whichever Google account the browser has first. */
  private gmailUrl(): string {
    return `https://mail.google.com/mail/?authuser=${encodeURIComponent(this.gmail.latest()?.email ?? '0')}`;
  }
}
