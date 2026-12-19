import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

import { API } from './api';
import { QUIET } from './error.interceptor';
import { RunItem, SkillRun } from './models';

// Quiet: the page shows why it failed (no Job Search folder) in place of a toast.
const quiet = { context: new HttpContext().set(QUIET, true) };

/** One skill in the list (GLOSSARY.md: Skill), from its SKILL.md frontmatter. */
export interface SkillItem extends SkillSummary {
  name: string;
  description: string;
  /** "" when the skill takes no arguments. */
  argument_hint: string;
  /** The newest run of this skill, or null. */
  last_run: RunItem | null;
  /** A skill change is open. */
  has_change: boolean;
}

/** Claude's summary of SKILL.md; null and stale when missing or the file changed since. */
export interface SkillSummary {
  summary: string | null;
  reads: string[];
  writes: string[];
  stale: boolean;
}

export interface SkillsList {
  skills: SkillItem[];
  /** The fixed documents shown read-only: answer-voice.md, voice-learnings.md. */
  documents: string[];
}

export interface SkillDetail extends SkillSummary {
  name: string;
  frontmatter: Record<string, unknown>;
  body: string;
  /** The whole SKILL.md. */
  text: string;
  /** SHA-256 of SKILL.md's bytes. */
  hash: string;
  last_run: RunItem | null;
  change: SkillChange | null;
  /** Earlier versions of SKILL.md, newest first. */
  backups: SkillBackup[];
}

/** One earlier SKILL.md: its file name in the skill's backup folder and when it was taken (UTC ISO). */
export interface SkillBackup {
  name: string;
  time: string;
}

/** An open skill change (GLOSSARY.md): a read-only chat with Claude about one skill, ADR 0007. */
export interface SkillChange {
  messages: { role: 'user' | 'claude'; text: string }[];
  /** The written-up SKILL.md, empty until Write it up. */
  proposal: string;
  base_hash: string;
  /** The latest turn's run. */
  run: RunItem | null;
}

/** The Skills page: Job Search skills and documents, read only; skills change only through a skill change. */
@Injectable({ providedIn: 'root' })
export class SkillsService {
  private readonly http = inject(HttpClient);

  list() {
    return this.http.get<SkillsList>(`${API}/api/skills`, quiet);
  }

  get(name: string) {
    return this.http.get<SkillDetail>(`${API}/api/skills/${encodeURIComponent(name)}`, quiet);
  }

  /** Not quiet: a 409 (already running) or 503 toasts why. */
  summarize(name: string) {
    return this.http.post<SkillRun>(`${API}/api/skills/${encodeURIComponent(name)}/summarize`, {});
  }

  /** A run per skill whose summary is missing or stale. */
  summarizeAll() {
    return this.http.post<SkillRun[]>(`${API}/api/skills/summarize`, {});
  }

  /** Starts the skill's change (first message) or continues it; returns the turn's run. Not quiet: a 409 toasts. */
  change(name: string, message: string) {
    return this.http.post<SkillRun>(`${API}/api/skills/${encodeURIComponent(name)}/change`, { message });
  }

  /** Asks Claude, in the same session, for the whole new SKILL.md; it lands as the change's proposal. */
  writeUp(name: string) {
    return this.http.post<SkillRun>(`${API}/api/skills/${encodeURIComponent(name)}/change/write-up`, {});
  }

  /** Writes the proposal over SKILL.md (the old one backed up) and ends the change. 409/422 toast why. */
  approve(name: string) {
    return this.http.post<{ run: SkillRun | null }>(`${API}/api/skills/${encodeURIComponent(name)}/change/approve`, {});
  }

  /** Ends the change; SKILL.md is untouched. */
  discard(name: string) {
    return this.http.post<{ ok: boolean }>(`${API}/api/skills/${encodeURIComponent(name)}/change/discard`, {});
  }

  /** Writes a backup over SKILL.md (the current one backed up first). 409/404 toast why. */
  revert(name: string, backup: string) {
    return this.http.post<{ ok: boolean }>(`${API}/api/skills/${encodeURIComponent(name)}/revert`, { backup });
  }

  document(name: string) {
    return this.http.get<{ name: string; text: string }>(`${API}/api/skills/documents/${encodeURIComponent(name)}`, quiet);
  }
}
