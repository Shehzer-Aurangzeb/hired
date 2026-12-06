import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';

import { ProviderName } from '../../core/models';
import { ProviderService, describe } from '../../core/provider.service';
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
    </div>
  `,
})
export class SettingsPage implements OnInit {
  readonly providers = inject(ProviderService);
  private readonly toast = inject(ToastService);

  readonly provider = signal<ProviderName>('ollama');
  readonly model = signal('');
  readonly saving = signal(false);
  readonly testing = signal(false);
  readonly error = signal<string | null>(null);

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
