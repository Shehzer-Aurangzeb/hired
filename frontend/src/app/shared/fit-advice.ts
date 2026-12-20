import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { FitAnswer } from '../core/models';
import { verdict, verdictClass } from '../core/pipeline';
import { Icon } from './icon';

const SAID = { apply: 'Apply', maybe: 'Consider', skip: 'Skip' } as const;
const BAND = { Apply: 9, Consider: 5, Skip: 1 } as const;

/**
 * The fit's advice: whether to apply and why, and how. An email application
 * gets a banner with the posting's own sentence, so the form is skipped.
 */
@Component({
  selector: 'app-fit-advice',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    <div class="flex flex-col gap-3">
      <div>
        <p class="chip mb-1.5 font-semibold" [class]="tone()">{{ label() }}</p>
        <p class="text-[13px] leading-relaxed">{{ answer().verdict_reason || answer().summary }}</p>
      </div>
      @if (answer().apply_method === 'email') {
        <div class="border-accent/60 bg-accent-soft flex flex-col gap-1 rounded-lg border px-3.5 py-3" role="note">
          <p class="text-accent-fg flex items-center gap-1.5 text-[11px] font-semibold tracking-wide uppercase">
            <app-icon name="mail" [size]="12" />
            How to apply · by email
          </p>
          <p class="text-[14px] font-medium">
            Email your CV to
            <a class="link" [href]="'mailto:' + answer().apply_email">{{ answer().apply_email }}</a>. Skip the form.
          </p>
          <p class="text-fg-muted text-[12.5px] italic">From the posting: “{{ answer().apply_quote }}”</p>
        </div>
      } @else if (answer().verdict) {
        <p class="text-fg-muted text-[12.5px]">How to apply: through the posting's link or form. It names no email for applications.</p>
      }
    </div>
  `,
})
export class FitAdvice {
  readonly answer = input.required<FitAnswer>();
  protected readonly label = computed(() => {
    const said = this.answer().verdict;
    return said ? SAID[said] : verdict(this.answer().score);
  });
  protected readonly tone = computed(() => verdictClass(BAND[this.label()]));
}
