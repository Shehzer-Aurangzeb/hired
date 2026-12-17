import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { RunsService, command } from '../core/runs.service';

/**
 * Runs a skill: a white outline button showing the command in Geist Mono, with
 * a dot for the skill's last run (orange running, green done, quiet otherwise).
 * Disabled while the skill runs, since the server allows one run per skill.
 */
@Component({
  selector: 'app-run-button',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button
      type="button"
      class="btn btn-outline"
      [disabled]="last()?.status === 'running' || runs.pending().has(skill())"
      [attr.aria-label]="(label() || 'Run') + ' ' + command()"
      (click)="runs.start(skill(), args())"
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

  /** The list is newest first, so the first match is the skill's last run. */
  protected readonly command = computed(() => command(this.skill(), this.args()));
  protected readonly last = computed(() => this.runs.runs().find((run) => run.skill === this.skill()));
  protected readonly dot = computed(() => {
    const status = this.last()?.status;
    return status === 'running' ? 'bg-accent' : status === 'done' ? 'bg-ok' : 'bg-line-strong';
  });
}
