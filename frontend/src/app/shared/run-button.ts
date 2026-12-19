import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { RunsService, command, runDot } from '../core/runs.service';

/**
 * Runs a skill: a white outline button (or the view's one primary) showing the command in Geist Mono, with
 * a dot for the skill's last run (orange running, green done, quiet otherwise).
 * Disabled while the skill runs, since the server allows one run per skill.
 */
@Component({
  selector: 'app-run-button',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button
      type="button"
      class="btn"
      [class]="primary() ? 'bg-accent text-on-accent border-transparent hover:opacity-90' : 'btn-outline'"
      [disabled]="disabled() || running() || runs.pending().has(skill())"
      [attr.aria-label]="(label() || 'Run') + ' ' + command()"
      (click)="start() ? start()!() : runs.start(skill(), args())"
    >
      <span class="size-1.5 shrink-0 rounded-full" [class]="dot()" aria-hidden="true"></span>
      @if (label()) {
        <span>{{ label() }}</span>
      }
      <code class="font-mono text-[12.5px]">{{ command() }}</code>
    </button>
  `,
})
export class RunButton {
  protected readonly runs = inject(RunsService);
  readonly skill = input.required<string>();
  readonly args = input('');
  readonly label = input('');
  /** The view's one primary button, an orange accent fill (Theme A), instead of outline. */
  readonly primary = input(false);
  /** Also disabled for the caller's own reason (a required argument is empty). */
  readonly disabled = input(false);
  /** Starts the run another way (an endpoint that also records something); default POST /api/runs. */
  readonly start = input<(() => void) | null>(null);

  protected readonly command = computed(() => command(this.skill(), this.args()));
  /** The list is newest first, so the first match is the skill's last run; Hired's internal runs are not its own. */
  protected readonly last = computed(() => this.runs.runs().find((run) => run.skill === this.skill() && !run.internal));
  /** Any run of the skill holds it, internal ones too (the server allows one at a time). */
  protected readonly running = computed(() => this.runs.runs().some((run) => run.skill === this.skill() && run.status === 'running'));
  protected readonly dot = computed(() => runDot(this.last()?.status));
}
