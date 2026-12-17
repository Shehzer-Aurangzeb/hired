import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';
import { Application, Artifact, Contact, MailItem, MailKind, MailThread, SkillRun } from './models';

@Injectable({ providedIn: 'root' })
export class ApplicationsService {
  private readonly http = inject(HttpClient);

  /** Saves a posting, whether or not a CV was made for it. */
  create(body: Partial<Application>): Observable<Application> {
    return this.http.post<Application>(`${API}/api/applications`, body);
  }

  list(): Observable<Application[]> {
    return this.http.get<Application[]>(`${API}/api/applications`);
  }

  get(id: number): Observable<Application> {
    return this.http.get<Application>(`${API}/api/applications/${id}`);
  }

  patch(id: number, changes: Partial<Application>): Observable<Application> {
    return this.http.patch<Application>(`${API}/api/applications/${id}`, changes);
  }

  /** The application's mail as threads, newest thread first, with each message's new text. */
  threads(applicationId: number): Observable<MailThread[]> {
    return this.http.get<MailThread[]>(`${API}/api/mail/threads`, { params: { application: applicationId } });
  }

  getMail(mailId: number): Observable<MailItem> {
    return this.http.get<MailItem>(`${API}/api/mail/${mailId}`);
  }

  /** Starts /answer-writer's first draft, or with a message continues that conversation. */
  draftReply(mailId: number, message = ''): Observable<SkillRun> {
    return this.http.post<SkillRun>(`${API}/api/mail/${mailId}/draft`, message ? { message } : {});
  }

  useDraft(mailId: number): Observable<MailItem> {
    return this.http.post<MailItem>(`${API}/api/mail/${mailId}/use-draft`, {});
  }

  markSent(mailId: number): Observable<MailItem> {
    return this.http.post<MailItem>(`${API}/api/mail/${mailId}/mark-sent`, {});
  }

  /** Shehzar's kind for one email (sorted_by "you"): no re-sort or model pass changes it. */
  changeKind(mailId: number, kind: MailKind): Observable<MailItem> {
    return this.http.patch<MailItem>(`${API}/api/mail/${mailId}`, { kind });
  }

  /** Adds a person to the posting's outreach. The server gives it an id. */
  addContact(id: number, contact: Omit<Contact, 'id' | 'created_at'>): Observable<Contact> {
    return this.http.post<Contact>(`${API}/api/applications/${id}/outreach`, contact);
  }

  saveContact(id: number, contact: Contact): Observable<Contact> {
    return this.http.put<Contact>(`${API}/api/applications/${id}/outreach/${contact.id}`, contact);
  }

  deleteContact(id: number, contactId: string): Observable<void> {
    return this.http.delete<void>(`${API}/api/applications/${id}/outreach/${contactId}`);
  }

  /** Writes an email or a form answer from the application and keeps it on the row. */
  writeArtifact(
    id: number,
    body: {
      kind: 'email' | 'answer';
      question?: string;
      model?: string;
      /** A draft to rewrite, and what to change about it. */
      draft?: string;
      change?: string;
    },
  ): Observable<Artifact> {
    return this.http.post<Artifact>(`${API}/api/applications/${id}/artifacts`, body);
  }

  /** Temporary: rebuilds the stored PDF. Remove with POST /api/reexport and its button. */
  reexport(id: number): Observable<{ filename: string; page_count: number; dropped: string[] }> {
    return this.http.post<{ filename: string; page_count: number; dropped: string[] }>(
      `${API}/api/reexport`,
      { application_id: id },
    );
  }

  /** Also deletes the PDF. Confirm before calling. */
  delete(id: number): Observable<void> {
    return this.http.delete<void>(`${API}/api/applications/${id}`);
  }

  pdfUrl(id: number): string {
    return `${API}/api/applications/${id}/pdf`;
  }
}
