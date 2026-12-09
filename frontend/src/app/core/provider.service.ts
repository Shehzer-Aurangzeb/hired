import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';

import { API } from './api';
import { ProviderInfo, ProviderName } from './models';

export const PROVIDER_LABELS: Record<string, string> = {
  ollama: 'Local model',
  claude_code: 'Claude Code',
  claude_chat: 'Claude Code chat',
  demo: 'Demo',
};

/** The engine every task runs on, chosen in Settings and stored on the server. */
@Injectable({ providedIn: 'root' })
export class ProviderService {
  private readonly http = inject(HttpClient);

  readonly info = signal<ProviderInfo | null>(null);

  /** "Claude Code · sonnet", for the chip beside the work it does. */
  readonly label = computed(() => {
    const info = this.info();
    return info ? describe(info.provider, info.model) : '';
  });

  load(): Observable<ProviderInfo> {
    return this.http
      .get<ProviderInfo>(`${API}/api/settings/provider`)
      .pipe(tap((info) => this.info.set(info)));
  }

  /** Load for display only; a failure just leaves the chip blank. */
  refresh(): void {
    this.load().subscribe({ error: () => this.info.set(null) });
  }

  save(provider: ProviderName, model: string): Observable<ProviderInfo> {
    return this.http
      .put<ProviderInfo>(`${API}/api/settings/provider`, { provider, model })
      .pipe(tap((info) => this.info.set(info)));
  }

  /** One tiny call to the given choice, saved or not. Saves nothing. */
  test(provider: ProviderName, model: string): Observable<{ ok: boolean; provider: string; model: string }> {
    return this.http.post<{ ok: boolean; provider: string; model: string }>(
      `${API}/api/settings/provider/test`,
      { provider, model },
    );
  }
}

/** A provider and model as people read them. Blank on rows from before providers. */
export function describe(provider: string, model: string): string {
  if (!provider) {
    return model;
  }
  const name = PROVIDER_LABELS[provider] ?? provider;
  return model && model !== provider ? `${name} · ${model}` : name;
}
