import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';
import { OutreachChannel, OutreachMessage } from './models';

/** A person in outreach (GLOSSARY.md: Person), with their state today (backend/app/people.py). */
export interface Person {
  id: number;
  name: string;
  company: string;
  title: string;
  channel: OutreachChannel;
  link: string;
  application_id: number | null;
  notes: string;
  /** Oldest first. */
  messages: OutreachMessage[];
  /** YYYY-MM-DD: the newest date recorded. */
  last_touch: string | null;
  /** YYYY-MM-DD each step happened; null until it does. Moved only by Sent and Stop. */
  sent_on: string | null;
  accepted_on: string | null;
  messaged_on: string | null;
  followed_up_on: string | null;
  replied_on: string | null;
  stopped_on: string | null;
  /** YYYY-MM-DD set by the skill, the log, Sent or by hand; wins over the computed due date. */
  follow_up_due: string | null;
  status: 'not_sent' | 'sent' | 'accepted' | 'messaged' | 'followed_up' | 'replied' | 'stopped';
  /** "Note sent", "Accepted, followed up", "Not sent", "Stopped, no reply". */
  status_text: string;
  /** YYYY-MM-DD */
  due: string | null;
  is_due: boolean;
  overdue: number;
  /** "Accepted 9 days ago", "1 day overdue", "Due today": orange when overdue. */
  why_lead: string;
  /** "send the longer message", "one gentle follow-up". */
  why_tail: string;
  stopped_reason: 'by_hand' | 'no_reply' | null;
  /** Which draft the row offers when due. */
  draft: 'message' | 'follow-up' | null;
}

export interface PeoplePage {
  counts: { people: number; accepted: number; replied: number };
  /** Most overdue first. */
  due: Person[];
  /** In flight first, then not sent, replied, stopped. */
  waiting: Person[];
}

/** What the application panel writes on a person (backend/app/outreach.py PersonIn). */
export type PersonIn = Pick<Person, 'name' | 'title' | 'channel' | 'link' | 'notes' | 'follow_up_due' | 'messages'>;

/** The Outreach page and the application panel (backend/app/people.py, outreach.py). */
@Injectable({ providedIn: 'root' })
export class PeopleService {
  private readonly http = inject(HttpClient);

  get(): Observable<PeoplePage> {
    return this.http.get<PeoplePage>(`${API}/api/people`);
  }

  /** The people on one application, oldest first. */
  forApplication(applicationId: number): Observable<Person[]> {
    return this.http.get<Person[]>(`${API}/api/applications/${applicationId}/people`);
  }

  add(applicationId: number, person: PersonIn): Observable<Person> {
    return this.http.post<Person>(`${API}/api/applications/${applicationId}/people`, person);
  }

  /** Replaces the person's own fields; their dates stay. */
  save(id: number, person: PersonIn): Observable<Person> {
    return this.http.put<Person>(`${API}/api/people/${id}`, person);
  }

  remove(id: number): Observable<void> {
    return this.http.delete<void>(`${API}/api/people/${id}`);
  }

  /** Records the next step today: the note, the longer message or the follow-up. */
  sent(id: number): Observable<Person> {
    return this.http.post<Person>(`${API}/api/people/${id}/sent`, {});
  }

  /** Hides the person from Today and Due until the date (YYYY-MM-DD, after today). */
  remind(id: number, on: string): Observable<Person> {
    return this.http.post<Person>(`${API}/api/people/${id}/remind`, { on });
  }

  /** Stops the person by hand. */
  stop(id: number): Observable<Person> {
    return this.http.post<Person>(`${API}/api/people/${id}/stop`, {});
  }
}
