import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';
import { SkillRun } from './models';

/** An open-source issue to work on (GLOSSARY.md: OSS pick), written by the oss skills through cli.py. */
export interface OssPick {
  id: number;
  url: string;
  /** owner/repo */
  repo: string;
  number: number;
  title: string;
  note: string;
  minutes: number;
  do_today: boolean;
  position: number;
  state: 'picked' | 'started' | 'dropped';
}

/** A pull request Shehzar opened, written by the oss skills through cli.py. */
export interface OssPr {
  id: number;
  url: string;
  /** owner/repo */
  repo: string;
  number: number;
  issue: number | null;
  title: string;
  /** YYYY-MM-DD */
  opened: string | null;
  state: 'open' | 'merged' | 'adapted' | 'closed' | 'blocked';
  /** YYYY-MM-DD: merged, adapted or closed. */
  ended: string | null;
  /** ISO, UTC: a person's newest comment. */
  last_review: string | null;
}

/** A repo looked at as a place to contribute (GLOSSARY.md: OSS project). */
export interface OssProject {
  /** owner/repo */
  repo: string;
  status: 'suggested' | 'active' | 'paused' | 'dropped';
  /** Scanned by /oss-picks for fresh issues. */
  watched: boolean;
  /** MD, written by the skills through cli.py oss-project. */
  notes: string;
}

/** An open PR, with its age in days (null with no opened date). */
export interface OssWaitingPr extends OssPr {
  age: number | null;
  /** Over 21 days with no human review in the last 21: time for a polite ping. */
  flagged: boolean;
}

export interface OssPage {
  header: { picks: number; waiting: number; merged: number; adapted: number; watched: number };
  /** The first do-today open pick, else the first by position; null with none open. */
  next: OssPick | null;
  /** The other open picks, by position. */
  picks: OssPick[];
  /** Open PRs, oldest first. */
  waiting: OssWaitingPr[];
  /** Merged and adapted PRs, newest first. */
  shipped: OssPr[];
  /** Every OSS project, in the order added. Watched ones are the watch list. */
  projects: OssProject[];
}

/** Where an issue or PR stands on GitHub (backend/app/github.py). Shown, never saved. */
export interface GithubStatus {
  /** "Available", "Taken", "Closed · fixed", "Merged", "Changes requested", ... */
  label: string;
  /** ok: go ahead, or done well; warn: someone else has it, or changes asked; muted: the rest. */
  tone: 'ok' | 'warn' | 'muted';
  detail: string;
}

export interface GithubCheck {
  /** By pick id and PR id. */
  picks: Record<number, GithubStatus>;
  prs: Record<number, GithubStatus>;
  /** The hourly limit ran out part way; the items checked before it are in. */
  error: string | null;
}

/** The Open source page (backend/app/oss.py). */
@Injectable({ providedIn: 'root' })
export class OssService {
  private readonly http = inject(HttpClient);

  get(): Observable<OssPage> {
    return this.http.get<OssPage>(`${API}/api/oss`);
  }

  /** Marks the pick started and launches /oss-contribute with its issue URL. */
  start(id: number): Observable<SkillRun> {
    return this.http.post<SkillRun>(`${API}/api/oss/picks/${id}/start`, {});
  }

  /** Asks GitHub where every open pick and open PR stands. */
  check(): Observable<GithubCheck> {
    return this.http.post<GithubCheck>(`${API}/api/oss/check`, {});
  }

  drop(id: number): Observable<OssPick> {
    return this.http.post<OssPick>(`${API}/api/oss/picks/${id}/drop`, {});
  }
}
