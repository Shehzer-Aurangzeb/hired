import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';

/** A hackathon or meetup (GLOSSARY.md: Event), written by the hackathons and volunteer-search skills through cli.py. */
export interface HubEvent {
  id: number;
  kind: 'hackathon' | 'meetup';
  name: string;
  where: string;
  /** The raw dates text. */
  dates: string;
  /** YYYY-MM-DD */
  start: string | null;
  end: string | null;
  deadline: string | null;
  /** 0 to 10; null when not scored. */
  fit: number | null;
  /** The status, or joined. */
  status: string;
  decision: 'joined' | 'skipped' | null;
  link: string;
  note: string;
  /** Day of the month it starts (or its deadline); null with no date. */
  day: number | null;
  /** "1 day", "18 days", "deadline", or "" with no date. */
  span: string;
  /** The write-up's notes as bullets: "What it is", "What to expect", ...; label "" when unlabelled. */
  about: { label: string; text: string }[];
  /** The event's log, MD; "" with none. */
  log: string;
}

export interface EventsPage {
  /** By month in date order, "No date yet" last. */
  months: { name: string; events: HubEvent[] }[];
  /** "Volunteering is covered: NAME, NOTE" or "Volunteering: N leads in progress"; null with no leads. */
  volunteering: string | null;
}

export type EventAction = 'join' | 'skip' | 'clear';

/** The Events page (backend/app/events.py). */
@Injectable({ providedIn: 'root' })
export class EventsService {
  private readonly http = inject(HttpClient);

  get(): Observable<EventsPage> {
    return this.http.get<EventsPage>(`${API}/api/events`);
  }

  /** Sets (join, skip) or clears the Hired-owned decision; returns the event as the page shows it. */
  decide(id: number, action: EventAction): Observable<HubEvent> {
    return this.http.post<HubEvent>(`${API}/api/events/${id}/${action}`, {});
  }
}
