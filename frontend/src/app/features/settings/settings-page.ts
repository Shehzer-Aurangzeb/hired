import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';

import { ActivatedRoute, Router } from '@angular/router';

import { ago } from '../../core/dates';
import { GmailService } from '../../core/gmail.service';
import { ProviderName } from '../../core/models';
import { ProviderService, describe } from '../../core/provider.service';
import { Theme, ThemeService } from '../../core/theme.service';
import { ToastService } from '../../core/toast.service';
import { Icon } from '../../shared/icon';

@Component({
  selector: 'app-settings-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <div class="mx-auto max-w-xl p-6">
      <h1 class="mb-1 text-lg font-semibold">Settings</h1>
      <p class="text-fg-muted mb-5 text-[13px] leading-relaxed">
        The engine that scores postings, chooses CV bullets and writes emails. Every engine
        follows the same rules in <code class="mono">prompts/</code>, and every answer is checked
        before it is saved, so switching changes how good the results are, not what may be saved.
      </p>

      @if (providers.info()?.demo) {
        <p class="border-warn/50 bg-warn-soft text-warn rounded-card mb-4 border px-3 py-2 text-[12px]">
          Demo mode answers with canned replies. The setting below is ignored.
        </p>
      }

      <fieldset class="card mb-4 p-4">
        <legend class="sr-only">Provider</legend>
        <label class="mb-3 flex cursor-pointer items-start gap-3">
          <input type="radio" name="provider" class="mt-1" value="ollama"
                 [checked]="provider() === 'ollama'" (change)="choose('ollama')" />
          <span>
            <span class="block text-[14px] font-medium">Local model (Ollama)</span>
            <span class="text-fg-muted block text-[12px]">
              Free and private: runs on this computer. Slower, and a small model judges less
              well. Hired sends it only the parts of your profile a posting needs.
            </span>
          </span>
        </label>
        <label class="flex cursor-pointer items-start gap-3">
          <input type="radio" name="provider" class="mt-1" value="claude_code"
                 [checked]="provider() === 'claude_code'" (change)="choose('claude_code')" />
          <span>
            <span class="block text-[14px] font-medium">Claude Code</span>
            <span class="text-fg-muted block text-[12px]">
              Runs <code class="mono">claude -p</code> on this computer with the account you are
              signed in to in your terminal: no API key. On a company account, check that your
              employer allows personal use.
            </span>
          </span>
        </label>
      </fieldset>

      <div class="card mb-4 p-4">
        <label class="label" for="model">Model</label>
        @if (provider() === 'ollama') {
          @if (localModels().length) {
            <select id="model" class="select mono" [value]="model()"
                    (change)="model.set($any($event.target).value)">
              @for (name of localModels(); track name) {
                <option [value]="name" [selected]="name === model()">{{ name }}</option>
              }
            </select>
          } @else {
            <p class="text-warn text-[12px]">
              Ollama is not running or has no models. Start it with
              <code class="mono">ollama serve</code> and pull one, for example
              <code class="mono">ollama pull granite3.3:8b</code>.
            </p>
          }
        } @else {
          <select id="model" class="select mono" [value]="model()"
                  (change)="model.set($any($event.target).value)">
            @for (m of claudeModels(); track m[0]) {
              <option [value]="m[0]" [selected]="m[0] === model()">{{ m[1] }}</option>
            }
          </select>
          <p class="text-fg-subtle mt-1 text-[11px]">
            The default is whatever your Claude Code uses. Your plan may not include every model: Test connection tells you.
          </p>
        }
      </div>

      @if (error()) {
        <p class="border-danger/50 bg-danger-soft text-danger rounded-card mb-4 border px-3 py-2 text-[12px]" role="alert">
          {{ error() }}
        </p>
      }

      <div class="flex items-center gap-2">
        <button type="button" class="btn btn-primary" [disabled]="busy() || !canSave()" (click)="save()">
          Save
        </button>
        <button type="button" class="btn btn-outline" [disabled]="busy()" (click)="test()"
                title="One tiny call with the choice above, saved or not, so a broken login shows here.">
          @if (testing()) {
            <app-icon name="refresh" [size]="14" class="animate-spin" />
            Testing
          } @else {
            Test connection
          }
        </button>
        <span class="text-fg-subtle ml-auto text-[12px]">
          @if (unsaved()) {
            <span class="text-warn">Not saved yet.</span>
          }
          @if (providers.label()) {
            In use: {{ providers.label() }}
          }
        </span>
      </div>

      <h2 class="mt-8 mb-3 text-[15px] font-semibold">Gmail</h2>
      <div class="card mb-4 p-4 text-[13px]">
        @if (providers.info()?.demo) {
          <p class="text-fg-muted">Gmail is off in demo mode.</p>
        } @else if (!gmail()) {
          <p class="text-fg-muted">{{ gmailLoadError() ? 'Could not load the Gmail connection.' : 'Loading…' }}</p>
        } @else if (!gmail()!.set_up) {
          <p class="mb-2">Gmail is not set up. Create a Google client once:</p>
          <ol class="text-fg-muted list-decimal space-y-1 pl-5 text-[12px] leading-relaxed">
            <li>In Google Cloud Console, create a project (for example, "Hired").</li>
            <li>APIs &amp; Services → Library → enable the <b>Gmail API</b>.</li>
            <li>
              Google Auth Platform → Branding and Audience: user type <b>External</b>, app name
              "Hired", your email as support and developer contact. Under Data access add the scope
              <code class="mono">https://www.googleapis.com/auth/gmail.readonly</code>. Leave
              publishing at <b>Testing</b> and add your Gmail address under <b>Test users</b>.
            </li>
            <li>Clients → Create client → type <b>Desktop app</b>, name "Hired". Copy the client ID and secret.</li>
            <li>
              Put them in <code class="mono">backend/.env</code> as
              <code class="mono">HIRED_GOOGLE_CLIENT_ID=…</code> and
              <code class="mono">HIRED_GOOGLE_CLIENT_SECRET=…</code>, then run
              <code class="mono">bin/hired restart</code>.
            </li>
          </ol>
          <p class="text-fg-subtle mt-2 text-[11px]">
            While the app is in Testing, Google expires the sign-in after 7 days and Hired asks you to reconnect.
          </p>
        } @else {
          @if (gmailError()) {
            <p class="border-danger/50 bg-danger-soft text-danger rounded-card mb-3 border px-3 py-2 text-[12px]" role="alert">
              {{ gmailError() }}
            </p>
          }
          <div class="flex flex-wrap items-center gap-3">
            @if (gmail()!.connected) {
              <span class="flex min-w-0 items-center gap-2">
                <span class="size-1.5 shrink-0 rounded-full" aria-hidden="true"
                      [class.bg-warn]="gmail()!.needs_reconnect" [class.bg-ok]="!gmail()!.needs_reconnect"></span>
                <span class="truncate font-medium">{{ gmail()!.email }}</span>
                @if (gmail()!.needs_reconnect) {
                  <span class="text-warn">needs reconnecting</span>
                }
              </span>
            }
            @if (!gmail()!.connected || gmail()!.needs_reconnect) {
              <button type="button" class="btn btn-outline gap-2.5" [disabled]="gmailBusy()" (click)="connectGmail()">
                <!-- Google's "G" mark, as its sign-in button guidelines draw it. -->
                <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
                  <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
                  <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
                  <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
                  <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
                </svg>
                {{ gmail()!.connected ? 'Reconnect with Google' : 'Continue with Google' }}
              </button>
            }
            @if (gmail()!.connected) {
              <button type="button" class="btn btn-ghost ml-auto" [disabled]="gmailBusy()" (click)="disconnectGmail()"
                      title="Revokes Hired's access at Google and forgets the token.">
                Disconnect
              </button>
            }
          </div>
          @if (gmail()!.connected || gmail()!.mail_count) {
            <div class="text-fg-muted mt-3 flex flex-wrap items-center gap-2 text-[12px]">
              <span class="mr-auto">{{ gmailSynced() }}</span>
              @if (gmail()!.connected && !gmail()!.needs_reconnect) {
                <button type="button" class="btn btn-outline" [disabled]="gmailBusy()" (click)="syncGmail()">
                  @if (gmailSyncing()) {
                    <app-icon name="refresh" [size]="14" class="animate-spin" />
                    Syncing
                  } @else {
                    Sync now
                  }
                </button>
              }
              @if (gmail()!.mail_count) {
                <button type="button" class="btn btn-ghost" [disabled]="gmailBusy()" (click)="deleteMail()"
                        title="Deletes Hired's copy. Gmail keeps the mail.">
                  Delete synced mail
                </button>
              }
            </div>
          }
          <p class="text-fg-subtle mt-3 text-[12px]">Read-only. Hired never sends, changes or deletes mail.</p>
        }
      </div>

      <h2 class="mt-8 mb-1 text-[15px] font-semibold">Appearance</h2>
      <p class="text-fg-muted mb-3 text-[13px]">System follows your Mac. Saved in this browser.</p>
      <fieldset class="card flex gap-6 p-4">
        <legend class="sr-only">Appearance</legend>
        @for (option of themes; track option.value) {
          <label class="flex cursor-pointer items-center gap-2 text-[14px] font-medium">
            <input type="radio" name="theme" [value]="option.value"
                   [checked]="theme.theme() === option.value" (change)="theme.set(option.value)" />
            {{ option.label }}
          </label>
        }
      </fieldset>
    </div>
  `,
})
export class SettingsPage implements OnInit {
  readonly providers = inject(ProviderService);
  private readonly toast = inject(ToastService);
  readonly theme = inject(ThemeService);
  readonly themes: { value: Theme; label: string }[] = [
    { value: 'system', label: 'System' },
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' },
  ];

  readonly provider = signal<ProviderName>('ollama');
  readonly model = signal('');
  readonly saving = signal(false);
  readonly testing = signal(false);
  readonly error = signal<string | null>(null);

  private readonly gmailApi = inject(GmailService);
  // The service's copy, so the footer and this page never disagree.
  readonly gmail = this.gmailApi.latest;
  readonly gmailLoadError = signal(false);
  readonly gmailBusy = signal(false);
  readonly gmailSyncing = signal(false);
  readonly gmailSynced = computed(() => {
    const status = this.gmail();
    if (!status) return '';
    const count = `${status.mail_count} ${status.mail_count === 1 ? 'email' : 'emails'}`;
    if (!status.connected) return `${count} kept`;
    return `${status.last_sync ? `Synced ${ago(status.last_sync)}` : 'Not synced yet'} · ${count}`;
  });
  /** Google's callback sends a failed sign-in back here as ?gmail_error=. */
  private readonly router = inject(Router);
  private readonly callbackError = signal(inject(ActivatedRoute).snapshot.queryParamMap.get('gmail_error'));
  readonly gmailError = computed(() => this.callbackError() || this.gmail()?.last_error || '');

  readonly busy = computed(() => this.saving() || this.testing());
  readonly localModels = computed(() => this.providers.info()?.local_models ?? []);
  readonly canSave = computed(() => this.provider() !== 'ollama' || !!this.model());
  readonly claudeModels = computed(() => this.providers.info()?.claude_models ?? [['', "Claude Code's default"]]);
  /** The choice on screen differs from the one in use. */
  readonly unsaved = computed(() => {
    const info = this.providers.info();
    return !!info && info.provider !== 'demo' && (info.provider !== this.provider() || info.model !== this.model());
  });

  ngOnInit(): void {
    if (this.callbackError()) {
      // Shown once: a reload, or a crafted link, should not bring it back.
      void this.router.navigate([], { queryParams: { gmail_error: null }, queryParamsHandling: 'merge', replaceUrl: true });
    }
    this.gmailApi.status().subscribe({
      next: (status) => this.gmail.set(status),
      error: () => this.gmailLoadError.set(true),
    });
    this.providers.load().subscribe({
      next: (info) => {
        if (info.provider !== 'demo') {
          this.provider.set(info.provider);
          this.model.set(info.model);
        }
        // The picker shows its first option; make that the value too.
        if (this.provider() === 'ollama' && !info.local_models.includes(this.model())) {
          this.model.set(info.local_models[0] ?? '');
        }
      },
      error: () => this.error.set('Could not load the current setting.'),
    });
  }

  connectGmail(): void {
    this.gmailBusy.set(true);
    this.gmailApi.connect().subscribe({
      // A full page load: Google's consent screen, then back to /settings.
      next: ({ url }) => (window.location.href = url),
      error: () => this.gmailBusy.set(false),
    });
  }

  syncGmail(): void {
    this.gmailBusy.set(true);
    this.gmailSyncing.set(true);
    const done = () => {
      this.gmailBusy.set(false);
      this.gmailSyncing.set(false);
    };
    const before = this.gmail()?.mail_count ?? 0;
    // A failed sync answers with its error in the status, shown above.
    this.gmailApi.sync().subscribe({
      next: (status) => {
        this.gmail.set(status);
        done();
        if (status.last_error) return;
        const added = status.mail_count - before;
        this.toast.ok(added > 0 ? `${added} new ${added === 1 ? 'email' : 'emails'}.` : 'No new mail.');
      },
      error: done,
    });
  }

  deleteMail(): void {
    const count = this.gmail()?.mail_count ?? 0;
    if (!confirm(`Delete ${count === 1 ? 'the synced email' : `the ${count} synced emails`} from Hired? Gmail keeps them, and the next sync brings only newer mail.`)) {
      return;
    }
    this.gmailBusy.set(true);
    this.gmailApi.deleteMail().subscribe({
      next: (status) => {
        this.gmail.set(status);
        this.gmailBusy.set(false);
        this.toast.ok('Synced mail deleted from Hired.');
      },
      error: () => this.gmailBusy.set(false),
    });
  }

  disconnectGmail(): void {
    this.gmailBusy.set(true);
    this.gmailApi.disconnect().subscribe({
      next: (status) => {
        this.gmail.set(status);
        this.callbackError.set(null);
        this.gmailBusy.set(false);
        this.toast.ok('Gmail disconnected. Hired can no longer read your mail.');
      },
      error: () => this.gmailBusy.set(false),
    });
  }

  choose(provider: ProviderName): void {
    this.provider.set(provider);
    this.model.set(provider === 'ollama' ? (this.localModels()[0] ?? '') : '');
  }

  save(): void {
    this.saving.set(true);
    this.error.set(null);
    this.providers.save(this.provider(), this.model().trim()).subscribe({
      next: () => {
        this.saving.set(false);
        this.toast.ok('Saved. New fits and CVs use this.');
      },
      error: (error) => {
        this.saving.set(false);
        this.error.set(error?.error?.detail ?? 'Could not save that.');
      },
    });
  }

  test(): void {
    this.testing.set(true);
    this.error.set(null);
    this.providers.test(this.provider(), this.model().trim()).subscribe({
      next: (result) => {
        this.testing.set(false);
        const saved = this.unsaved() ? ' Not saved yet: press Save to use it.' : '';
        this.toast.ok(`Connected: ${describe(result.provider, result.model)}.${saved}`);
      },
      error: (error) => {
        this.testing.set(false);
        this.error.set(error?.error?.detail ?? 'The provider did not answer.');
      },
    });
  }
}
