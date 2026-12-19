import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';

/** One interview process as a card (GLOSSARY.md: Interview process). */
export interface InterviewCard {
  id: number;
  company: string;
  role: string;
  /** The current stage's label, else the tracker's stage text. */
  stage: string;
  /** "today", "tomorrow", "in 5 days", "Jan 4", "time pending", "not booked". */
  chip: string;
  /** The next date is 2 days away or less. */
  hot: boolean;
  /** Null while active. */
  closed_reason: string | null;
  closed_on: string | null;
}

export interface InterviewsPage {
  counts: { active: number; volunteer: number; closed_this_month: number };
  /** Soonest first, undated after. */
  active: InterviewCard[];
  /** Newest first. */
  closed: InterviewCard[];
  /** ISO, UTC: the last import in this server process. */
  imported_at: string | null;
  errors: { file: string; message: string }[];
  /** Processes with no application, and ones kept though gone from the tracker. */
  notes: string[];
}

export interface InterviewDetail extends InterviewCard {
  stage_text: string;
  next_text: string;
  stages: string[];
  /** Index into stages; null when not set. */
  current: number | null;
  /** YYYY-MM-DD */
  next_date: string | null;
  next_label: 'time pending' | 'not booked';
  application_id: number | null;
  prep: { id: number; text: string; done: boolean }[];
  /** Newest day first. */
  asked: { id: number; question: string; answer: string; asked_on: string | null }[];
  sheet: boolean;
  /** Interview and rejection mail linked to this process, newest first. */
  mail: InterviewMail[];
}

export interface InterviewMail {
  id: number;
  subject: string;
  /** The sender's name, else their address. */
  from: string;
  /** ISO, UTC */
  received: string;
  thread_id: string;
}

/** PATCH /api/interviews/{id}: only the fields sent change. A label clears the date. */
export interface InterviewEdit {
  stages?: string[];
  /** Index into stages, from 0. */
  current?: number | null;
  next_date?: string | null;
  next_label?: 'time pending' | 'not booked';
  /** The full ordered list: kept by id, new ones (no id) added, missing ones removed. */
  prep?: { id?: number; text: string }[];
}

/** An interview/<slug>-answers.md file, as written. */
export interface AnswerSheet {
  file: string;
  text: string;
}

/** A "## " section of the story bank, in file order. */
export interface Story {
  title: string;
  body: string;
}

/** A "## " section of the platform files, root file first. */
export interface Platform {
  name: string;
  body: string;
}

/** The Interviews page (backend/app/interviews.py). */
@Injectable({ providedIn: 'root' })
export class InterviewsService {
  private readonly http = inject(HttpClient);

  get(): Observable<InterviewsPage> {
    return this.http.get<InterviewsPage>(`${API}/api/interviews`);
  }

  detail(id: number): Observable<InterviewDetail> {
    return this.http.get<InterviewDetail>(`${API}/api/interviews/${id}`);
  }

  edit(id: number, body: InterviewEdit): Observable<InterviewDetail> {
    return this.http.patch<InterviewDetail>(`${API}/api/interviews/${id}`, body);
  }

  sheet(id: number): Observable<AnswerSheet> {
    return this.http.get<AnswerSheet>(`${API}/api/interviews/${id}/sheet`);
  }

  stories(): Observable<Story[]> {
    return this.http.get<Story[]>(`${API}/api/interviews/stories`);
  }

  platforms(): Observable<Platform[]> {
    return this.http.get<Platform[]>(`${API}/api/interviews/platforms`);
  }

  /** One question per line; blanks and ones already logged are skipped. */
  logAsked(id: number, text: string, askedOn: string): Observable<InterviewDetail> {
    return this.http.post<InterviewDetail>(`${API}/api/interviews/${id}/asked`, {
      text,
      asked_on: askedOn,
    });
  }

  tick(id: number, itemId: number, done: boolean): Observable<unknown> {
    return this.http.put(`${API}/api/interviews/${id}/prep/${itemId}`, { done });
  }
}
