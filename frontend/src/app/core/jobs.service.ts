import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API } from './api';
import { QUIET } from './error.interceptor';

/** A posting a /job-search round found (GLOSSARY.md: Match). Null: the file didn't give it. */
export interface JobMatch {
  id: number;
  url: string;
  company: string;
  role: string;
  rating: 'Strong' | 'Good' | 'Stretch';
  /** The board, from the URL's host. */
  source: string;
  where: string | null;
  pay: string | null;
  /** Free text, as written. */
  posted: string | null;
  why_fits: string | null;
  watch_out: string | null;
  how_to_apply: string | null;
  details: string | null;
  posting: string;
  /** YYYY-MM-DD, from the file name. */
  found: string;
}

export interface MatchesPage {
  /** last_search: YYYY-MM-DD the last finished job-search run ended, or null. */
  header: { count: number; last_search: string | null };
  /** Strong, then Good, then Stretch; newest found first within each. */
  matches: JobMatch[];
}

/** A company the startup scout found (GLOSSARY.md: Startup). Null: the file didn't give it. */
export interface Startup {
  id: number;
  name: string;
  city: string | null;
  /** Free text, as written. */
  team_size: string | null;
  /** What they make, the one-liner. */
  what: string;
  raised: string | null;
  raised_link: string | null;
  fit: string | null;
  contribution: string | null;
  person: string | null;
  /** A URL, or text such as "none posted." */
  jobs_page: string | null;
  open_source: string | null;
  rank: number;
  /** YYYY-MM-DD, from the file name. */
  found: string;
  reached_out_at: string | null;
}

export interface StartupsPage {
  /** last_scout: YYYY-MM-DD the last finished startup-scout run ended, or null. */
  header: { open: number; reached_out: number; last_scout: string | null };
  /** Open first (newest round, then rank), then reached out (newest first). */
  startups: Startup[];
}

/** A place job search looks (GLOSSARY.md: Board). */
export interface Board {
  id: number;
  name: string;
  url: string | null;
  /** How to check it, as written. */
  notes: string;
  status: 'use' | 'sometimes' | 'dead';
  enabled: boolean;
  /** YYYY-MM-DD, or null: never searched yet. */
  last_searched: string | null;
}

const quiet = { context: new HttpContext().set(QUIET, true) };

/** The Jobs page (backend/app/jobs.py, startups.py). */
@Injectable({ providedIn: 'root' })
export class JobsService {
  private readonly http = inject(HttpClient);

  matches(): Observable<MatchesPage> {
    return this.http.get<MatchesPage>(`${API}/api/jobs/matches`);
  }

  startups(): Observable<StartupsPage> {
    return this.http.get<StartupsPage>(`${API}/api/jobs/startups`);
  }

  /** Enabled first, then by name. */
  boards(): Observable<Board[]> {
    return this.http.get<Board[]>(`${API}/api/jobs/boards`);
  }

  /** Adds a board, in use and enabled. Quiet: the Boards tab shows a 422 inline. */
  addBoard(board: { name: string; url: string; notes: string }): Observable<Board> {
    return this.http.post<Board>(`${API}/api/jobs/boards`, board, quiet);
  }

  /** Only the fields given change; the name is fixed after adding. An empty URL clears it. Quiet, as addBoard. */
  editBoard(id: number, changes: Partial<Omit<Board, 'id' | 'name' | 'last_searched'>>): Observable<Board> {
    return this.http.patch<Board>(`${API}/api/jobs/boards/${id}`, changes, quiet);
  }

  /** Keep: the match becomes a saved application and is deleted, with any repost
   *  of it, and a job starts that gets the fit (and the CV when `makeCv`). */
  keep(id: number, makeCv: boolean): Observable<{ application_id: number; removed: number[]; job_id: number }> {
    return this.http.post<{ application_id: number; removed: number[]; job_id: number }>(
      `${API}/api/jobs/matches/${id}/keep`,
      { make_cv: makeCv },
    );
  }

  /** Skip: deletes the match and remembers the role. Returns the match ids removed. */
  skip(id: number): Observable<{ removed: number[] }> {
    return this.http.post<{ removed: number[] }>(`${API}/api/jobs/matches/${id}/skip`, {});
  }

  /** Skip a startup: deletes it and its company never comes back. */
  skipStartup(id: number): Observable<{ removed: number[] }> {
    return this.http.post<{ removed: number[] }>(`${API}/api/jobs/startups/${id}/skip`, {});
  }

  /** Reach out: stamps the startup's reached_out_at; undo (reached = false) clears it. */
  reachOut(id: number, reached: boolean): Observable<unknown> {
    const url = `${API}/api/jobs/startups/${id}/reach-out`;
    return reached ? this.http.post(url, {}) : this.http.delete(url);
  }

  /** Skip company: blocks it with the reason; every match there is removed. */
  block(id: number, reason: string): Observable<{ removed: number[] }> {
    return this.http.post<{ removed: number[] }>(`${API}/api/jobs/matches/${id}/block`, { reason });
  }
}
