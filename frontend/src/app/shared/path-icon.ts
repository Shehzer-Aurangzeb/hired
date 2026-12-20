import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** A hub page icon: one 24x24 stroked path from core/pages.ts, drawn as the Nav artboard does. */
@Component({
  selector: 'app-path-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'inline-flex shrink-0' },
  template: `
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.7"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path [attr.d]="d()" />
    </svg>
  `,
})
export class PathIcon {
  readonly d = input.required<string>();
}
