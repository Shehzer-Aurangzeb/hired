import { ChangeDetectionStrategy, Component, ElementRef, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { GenerateService } from '../../core/generate.service';
import { scoreTone } from '../../core/pipeline';
import { FitAdvice } from '../../shared/fit-advice';
import { Icon } from '../../shared/icon';

/**
 * Check a posting he found himself, from Today: paste, fit, then add it or
 * skip it. Nothing is saved here; Add to Hired opens the fit on /generate,
 * where Make CV and Save without a CV save it.
 */
@Component({
  selector: 'app-posting-drawer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FitAdvice, FormsModule, Icon, RouterLink],
  template: `
    <dialog
      #dialog
      class="run-log !bg-raised"
      aria-labelledby="posting-title"
      (click)="$event.target === dialog && dialog.close()"
    >
      <div class="flex h-full flex-col">
        <div class="border-line flex items-center gap-3 border-b px-5 py-4">
          <h2 id="posting-title" class="text-[17px] font-semibold">Check a posting</h2>
          <span class="text-fg-subtle text-[12px]">Nothing is saved until you add it</span>
          <button type="button" class="btn btn-ghost ml-auto" aria-label="Close" (click)="dialog.close()">
            <app-icon name="x" [size]="16" />
          </button>
        </div>

        <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 py-4">
          <label for="posting-text" class="text-[13px] font-medium">Job posting</label>
          <textarea
            id="posting-text"
            class="border-line-strong bg-bg -mt-2.5 resize-y rounded-lg border px-3 py-2.5 text-[13px] leading-relaxed"
            [class]="gen.fit() && checked() ? 'h-28' : 'h-[50vh]'"
            placeholder="Paste the whole posting, top to bottom…"
            [(ngModel)]="text"
            (keydown.meta.enter)="check()"
            (keydown.control.enter)="check()"
          ></textarea>
          @if (!(gen.fit() && checked())) {
            <button type="button" class="btn btn-primary self-start" [disabled]="gen.checking() || text().trim().length < 80" (click)="check()">
              @if (gen.checking()) {
                <app-icon name="refresh" [size]="15" class="animate-spin" />
                Reading the posting
              } @else {
                <app-icon name="sparkles" [size]="15" />
                Check fit
              }
            </button>
          }

          @if (checked() && gen.fit(); as scored) {
            <section class="card flex flex-col gap-3 p-4" aria-live="polite">
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span class="font-semibold">{{ scored.parsed_jd.role || 'Role' }}</span>
                <span class="text-fg-muted text-[13px]">at {{ scored.parsed_jd.company || 'unknown company' }}</span>
                <span class="ml-auto text-[13px] font-semibold tabular-nums" [class]="tone(scored.fit.score)">Fit {{ scored.fit.score }} / 10</span>
              </div>
              @if (scored.answer.unpaid) {
                <span class="chip bg-danger-soft text-danger self-start font-semibold">Unpaid</span>
              } @else if (scored.answer.pay) {
                <span class="chip self-start">{{ scored.answer.pay }}</span>
              }
              <app-fit-advice [answer]="scored.answer" />
            </section>

            @if (scored.seen.length) {
              <p class="bg-warn-soft/50 text-warn rounded-lg px-3 py-2 text-[12.5px]">
                Already on file at {{ scored.parsed_jd.company }}:
                @for (prior of scored.seen; track prior.id; let last = $last) {
                  <a class="link" [routerLink]="['/applications', prior.id]">{{ prior.role }}</a> ({{ prior.status }}){{ last ? '' : ', ' }}
                }
              </p>
            }

            <div class="flex flex-col gap-1.5 text-[13px]">
              @if (scored.answer.met.length) {
                <span class="font-semibold">You meet</span>
                <span class="text-fg-muted">{{ names(scored.answer.met) }}</span>
              }
              @if (scored.answer.gaps.length) {
                <span class="mt-1.5 font-semibold">Gaps</span>
                <span class="text-fg-muted">{{ names(scored.answer.gaps) }}</span>
              }
            </div>
          }
        </div>

        @if (checked() && gen.fit()) {
          <div class="border-line flex flex-wrap gap-2 border-t px-5 py-3.5">
            <button type="button" class="btn btn-primary" (click)="add()">Add to Hired</button>
            <button type="button" class="btn btn-outline" (click)="skip()">Skip it</button>
            <button type="button" class="btn btn-ghost ml-auto" (click)="again()">Check another</button>
          </div>
        }
      </div>
    </dialog>
  `,
})
export class PostingDrawer {
  readonly gen = inject(GenerateService);
  private readonly router = inject(Router);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  readonly text = signal('');
  /** This drawer's own check finished: a fit left on /generate from before is not shown as this posting's. */
  readonly checked = signal(false);
  readonly tone = scoreTone;

  open(): void {
    this.dialog().nativeElement.showModal();
  }

  check(): void {
    const text = this.text().trim();
    if (text.length < 80 || this.gen.checking()) return;
    // A posting found by hand is new: it must not save onto a kept match's row.
    this.gen.kept.set(null);
    this.checked.set(false);
    this.gen.checkFit(text).subscribe(() => this.checked.set(true));
  }

  /** /generate shows this fit's step 2, with Make CV, Save without a CV and Skip. */
  add(): void {
    this.dialog().nativeElement.close();
    this.reset();
    void this.router.navigate(['/generate']);
  }

  skip(): void {
    this.gen.clear();
    this.reset();
    this.dialog().nativeElement.close();
  }

  again(): void {
    this.gen.clear();
    this.reset();
  }

  names(items: { requirement: string }[]): string {
    return items.map((i) => i.requirement).join(' · ');
  }

  private reset(): void {
    this.text.set('');
    this.checked.set(false);
  }
}
