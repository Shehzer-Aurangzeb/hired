import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';

import { API } from './api';
import { QUIET } from './error.interceptor';

/** Never carries a token: the backend keeps those. */
export interface GmailStatus {
  set_up: boolean;
  connected: boolean;
  email: string | null;
  needs_reconnect: boolean;
  last_error: string;
  /** ISO, UTC; null until the first sync. */
  last_sync: string | null;
  mail_count: number;
}

/** The read-only Gmail connection (backend/app/gmail.py). */
@Injectable({ providedIn: 'root' })
export class GmailService {
  private readonly http = inject(HttpClient);
  private readonly keep = tap<GmailStatus>((status) => this.latest.set(status));

  /** The last status any call returned: the footer reads it, so Sync now on Settings shows there at once. */
  readonly latest = signal<GmailStatus | null>(null);

  /** Quiet: demo mode answers 503 and Settings says so itself. */
  status(): Observable<GmailStatus> {
    return this.http.get<GmailStatus>(`${API}/api/gmail/status`, {
      context: new HttpContext().set(QUIET, true),
    }).pipe(this.keep);
  }

  /** Google's consent page for this flow; the browser goes there next. */
  connect(): Observable<{ url: string }> {
    return this.http.get<{ url: string }>(`${API}/api/gmail/connect`);
  }

  /** A failed sync still answers 200; the status carries last_error. 409 while one runs. */
  sync(): Observable<GmailStatus> {
    return this.http.post<GmailStatus>(`${API}/api/gmail/sync`, {}).pipe(this.keep);
  }

  /** The local copy only: Gmail is untouched. */
  deleteMail(): Observable<GmailStatus> {
    return this.http.delete<GmailStatus>(`${API}/api/gmail/mail`).pipe(this.keep);
  }

  disconnect(): Observable<GmailStatus> {
    return this.http.post<GmailStatus>(`${API}/api/gmail/disconnect`, {}).pipe(this.keep);
  }
}
