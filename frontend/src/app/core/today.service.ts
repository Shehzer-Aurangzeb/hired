import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, Subject } from 'rxjs';

import { API } from './api';
import { RunItem } from './models';

/** What Morning sweep started, and each skill it skipped with a short reason. */
export interface SweepResult {
  started: RunItem[];
  skipped: { skill: string; reason: string }[];
}

/** What a queue row's one action does: open its reply inline, run a skill, go to a page, open an outside URL, or open the run log. */
export type QueueAction =
  | { type: 'reply'; mail_id: number; label: string }
  | { type: 'run'; skill: string; args: string; label: string }
  | { type: 'open'; route: string; query?: Record<string, string>; label: string }
  | { type: 'link'; url: string; label: string }
  /** Opens the run log on a job waiting for its posting (backend/app/work.py). */
  | { type: 'log'; label: string };

/** One thing to do (GLOSSARY.md: Queue row). */
export interface QueueRow {
  key: string;
  source: string;
  /** The label shown: Reply, Message, PR, Issue, Merged… */
  kind: string;
  title: string;
  context: string;
  minutes: number;
  group: 'now' | 'today' | 'later';
  hot: boolean;
  /** YYYY-MM-DD, the day it first appeared. */
  since: string;
  done: boolean;
  /** Since an earlier day. */
  stale: boolean;
  action: QueueAction;
  /** Mail rows only: Gmail's preview, and whether a job-board tracker sent it (Clear takes it). */
  snippet?: string;
  old?: boolean;
  /** Outreach rows only: who a reminder is set on. */
  person_id?: number;
}

/** An application still at applied with nobody saved for it or its company. */
export interface UncontactedItem {
  key: string;
  application_id: number;
  company: string;
  role: string;
  fit_score: number;
  /** YYYY-MM-DD; null on a row that never recorded it. */
  applied_on: string | null;
  /** Past the 14 days or under fit 7: behind Show older. */
  older: boolean;
}

/** green ok, orange hot (needs him soon), blue info (booked, coming), gray wait, red no. */
export type BoardTone = 'hot' | 'info' | 'ok' | 'wait' | 'no';

/** One company with something going on: an interview process or its newest mail. */
export interface MotionItem {
  key: string;
  company: string;
  role: string;
  note: string;
  chip: string;
  tone: BoardTone;
  /** A rejection or a closed process: Clear takes it. */
  old: boolean;
  since: string;
  /** Where the row goes; "" for mail on no application. */
  route: string;
  query: Record<string, string> | null;
}

/** One pull request (or a GitHub thread on none), with its newest news. */
export interface OssItem {
  key: string;
  ref: string;
  title: string;
  url: string;
  chip: string;
  tone: BoardTone;
  note: string;
  old: boolean;
  since: string;
}

export interface BacklogItem {
  count: number;
  label: string;
  note: string;
  route: string;
}

export interface TodayQueue {
  /** YYYY-MM-DD, the backend's local day. */
  day: string;
  /** open, minutes and hot count open rows only. */
  header: {
    open: number;
    minutes: number;
    hot: number;
    applied_today: number;
    goal: number;
    /** ISO, UTC: Gmail's last sync; null when Gmail is not connected. */
    synced_at: string | null;
  };
  groups: { key: QueueRow['group']; title: string; rows: QueueRow[] }[];
  /** Today as a status page: what is in motion, what waits on him, who to contact, PRs, and counts for the rest. */
  board: {
    motion: MotionItem[];
    messages: QueueRow[];
    outreach: QueueRow[];
    uncontacted: UncontactedItem[];
    oss: OssItem[];
    backlog: BacklogItem[];
  };
  /** What starts from today to 6 days ahead, by date: events and interviews. */
  week: { date: string; dow: string; day: number; what: string; note: string }[];
  /** A queue source that failed: its rows are missing, the rest still load. */
  errors: { source: string; message: string }[];
}

/** The Today queue (backend/app/today.py). */
@Injectable({ providedIn: 'root' })
export class TodayService {
  private readonly http = inject(HttpClient);

  /** Fired after a row is marked or the inbox syncs: the side menu refetches its badge. */
  readonly changed = new Subject<void>();

  get(): Observable<TodayQueue> {
    return this.http.get<TodayQueue>(`${API}/api/today`);
  }

  /** Done or Dismiss a row; null clears the mark. Never changes the row's source. */
  mark(key: string, state: 'done' | 'dismissed' | null): Observable<unknown> {
    return this.http.put(`${API}/api/today/marks`, { key, state });
  }

  /** Dismisses every old board item: rejections, closed processes, merged PRs, tracker mail. */
  clear(): Observable<{ cleared: number }> {
    return this.http.post<{ cleared: number }>(`${API}/api/today/clear`, {});
  }

  /** Morning sweep: job-search, oss-picks and hackathons at once. A missing or busy skill is skipped, not an error. */
  sweep(): Observable<SweepResult> {
    return this.http.post<SweepResult>(`${API}/api/today/sweep`, {});
  }
}
