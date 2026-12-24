import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  signal,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { of, switchMap, tap, finalize, catchError, debounceTime, map } from 'rxjs';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';

import { GenerateService } from '../../core/generate.service';
import { Coverage, computeCoverage } from '../../core/coverage';
import { statusClass, scoreTone } from '../../core/pipeline';
import { ago } from '../../core/dates';
import { ApplicationsService } from '../../core/applications.service';
import { Application, CvSection, GeneratedCv } from '../../core/models';
import { ProfileService } from '../../core/profile.service';
import { ProviderService, describe } from '../../core/provider.service';
import { ToastService } from '../../core/toast.service';
import { FitAdvice } from '../../shared/fit-advice';
import { Icon } from '../../shared/icon';
import { BulletSelector } from './bullet-selector';

/** First line of jd_text when a kept match had no posting text (jobs.py FACTS_HEAD). */
const FACTS_HEAD = 'From a /job-search match; no posting text yet.';

/** Rough one-page budget in characters; the server makes the real call. */
const PAGE_BUDGET = 3000;

@Component({
  selector: 'app-generate-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, BulletSelector, FitAdvice, Icon, RouterLink],
  templateUrl: './generate-page.html',
})
export class GeneratePage {
  private readonly fb = inject(FormBuilder);
  private readonly toast = inject(ToastService);
  private readonly applications = inject(ApplicationsService);
  private readonly router = inject(Router);
  readonly gen = inject(GenerateService);
  readonly profile = inject(ProfileService).profile;

  readonly providers = inject(ProviderService);

  private readonly query = inject(ActivatedRoute).snapshot.queryParamMap;

  /** The kept application this New CV saves onto (?application=<id>, from Jobs), else null. */
  readonly kept = this.gen.kept;

  constructor() {
    // Which engine will answer, for the chip beside the posting.
    this.providers.refresh();
    const id = Number(this.query.get('application'));
    // Back on the same kept application: keep the draft, no second paid fit check.
    if (id && this.kept()?.id !== id) {
      this.applications.get(id, true).subscribe({
        next: (row) => this.openKept(row),
        // Said out loud, and back to a plain New CV, so a save never lands on a missing row.
        error: () => {
          this.toast.error('That application is gone. This is a new posting.');
          this.router.navigate(['/generate'], { replaceUrl: true });
        },
      });
    }
  }

  /** Earlier applications at this employer, minus the kept one being worked on. */
  readonly seen = computed(() => (this.gen.fit()?.seen ?? []).filter((p) => p.id !== this.kept()?.id));

  /** Prefills the posting and URL, then checks the fit. A match with no posting
   *  text keeps an empty box, so only the posting gets pasted. */
  private openKept(row: Application): void {
    this.gen.clear();
    this.kept.set(row);
    this.editing.set(false);
    if (row.jd_text.startsWith(FACTS_HEAD)) {
      this.form.reset();
      return;
    }
    this.form.setValue({ jd_text: row.jd_text });
    this.checkFit();
  }

  readonly editing = signal(false);
  private readonly sanitizer = inject(DomSanitizer);

  readonly zoom = signal<'fit' | 'actual'>('fit');

  readonly form = this.fb.nonNullable.group({
    jd_text: ['', [Validators.required, Validators.minLength(80)]],
  });

  /** Resets on a new result, but stays editable. */
  readonly sections = linkedSignal<CvSection[]>(() =>
    (this.gen.result()?.cv.sections ?? []).map((s) => ({ ...s, bullets: [...s.bullets] })),
  );

  readonly excluded = linkedSignal<unknown, Set<string>>({
    source: () => this.gen.result(),
    computation: () => new Set<string>(),
  });

  /** What gets exported: current order, exclusions applied. */
  readonly finalCv = computed<GeneratedCv | null>(() => {
    const result = this.gen.result();
    if (!result) {
      return null;
    }
    const excluded = this.excluded();
    return {
      ...result.cv,
      sections: this.sections()
        .map((section) => ({
          ...section,
          bullets: section.bullets.filter((b) => !excluded.has(b.id)),
        }))
        .filter((section) => section.bullets.length > 0),
    };
  });

  readonly selectedCount = computed(() =>
    this.finalCv()?.sections.reduce((n, s) => n + s.bullets.length, 0) ?? 0,
  );

  // Character estimate only, to warn early. The backend measures the real page.
  readonly pageLoad = computed(() => {
    const cv = this.finalCv();
    if (!cv) {
      return 0;
    }
    const body = cv.sections.flatMap((s) => s.bullets).reduce((n, b) => n + b.text.length, 0);
    return Math.round(((cv.summary.length + body) / PAGE_BUDGET) * 100);
  });

  /** Evidence is limited to bullets still selected on screen. */
  readonly coverage = computed<Coverage[]>(() => {
    const jd = this.gen.fit()?.parsed_jd;
    const cv = this.finalCv();
    if (!jd || !cv) {
      return [];
    }
    const onPage = new Set(cv.sections.flatMap((s) => s.bullets.map((b) => b.id)));
    const backing = (cv.coverage ?? []).map((c) => ({
      ...c,
      bullet_ids: c.bullet_ids.filter((id) => onPage.has(id)),
    }));
    const page = [
      ...cv.sections.flatMap((s) => s.bullets.map((b) => b.text)),
      cv.title,
      cv.summary,
      ...cv.skills_lines.flatMap((l) => l.items),
      ...cv.sections.flatMap((s) => s.stack),
    ].join(' ');
    return computeCoverage(jd, backing, page);
  });

  readonly requiredCovered = computed(() => {
    const required = this.coverage().filter((c) => c.required);
    return {
      hit: required.filter((c) => c.covered).length,
      evidenced: required.filter((c) => c.evidenced).length,
      total: required.length,
    };
  });

  /** Mentioned on the page but not backed by any bullet. */
  readonly unbacked = computed(() => this.coverage().filter((c) => c.covered && !c.evidenced));

  readonly coverageGroups = computed(() => [
    { label: 'Required', items: this.coverage().filter((c) => c.required) },
    { label: 'Preferred', items: this.coverage().filter((c) => !c.required) },
  ]);

  readonly blockers = computed(() =>
    (this.gen.result()?.flags ?? []).filter((f) => f.type === 'block'),
  );

  readonly warnings = computed(() =>
    (this.gen.result()?.flags ?? []).filter((f) => f.type === 'warn'),
  );

  readonly canExport = computed(
    () => this.selectedCount() > 0 && this.blockers().length === 0 && !this.gen.exporting(),
  );

  readonly jdLength = computed(() => this.form.controls.jd_text.value.length);

  readonly showForm = computed(() => this.editing() || !this.gen.fit());

  /** Scored, but no CV generated yet. */
  readonly deciding = computed(() => !!this.gen.fit() && !this.gen.result());

  /** Selection differs from what was suggested. */
  readonly edited = computed(() => {
    const suggested = this.gen.result()?.cv.sections ?? [];
    if (this.excluded().size > 0) {
      return true;
    }
    const order = (list: CvSection[]) =>
      list.map((s) => s.bullets.map((b) => b.id).join(',')).join('|');
    return order(suggested) !== order(this.sections());
  });

  /** Letter is 816px wide at 96dpi; the sheet renders at that width and scales. */
  readonly sheetScale = computed(() => (this.zoom() === 'fit' ? 0.62 : 1));

  /** Same HTML the PDF is printed from. Debounced, since every edit refetches. */
  private readonly previewHtml = toSignal(
    toObservable(this.finalCv).pipe(
      debounceTime(200),
      switchMap((cv) => (cv ? this.gen.preview(cv).pipe(catchError(() => of(''))) : of(''))),
    ),
    { initialValue: '' },
  );

  readonly sheet = computed<SafeHtml | null>(() => {
    const html = this.previewHtml();
    // Safe to bypass: this is our own server-rendered template, same as the PDF.
    return html ? this.sanitizer.bypassSecurityTrustHtml(html) : null;
  });

  /** PDF margins as padding. Keep in sync with MARGIN in render.py. */
  readonly sheetPad = '0.25in';

  /** One page of content: 11in minus two 0.25in margins, at 96dpi. */
  readonly PAGE = 1008;

  /** The iframe grows to fit its content so overflow past one page is visible. */
  readonly sheetHeight = signal(this.PAGE);

  fitSheet(event: Event): void {
    const frame = event.target as HTMLIFrameElement;
    const height = frame.contentDocument?.body?.scrollHeight;
    this.sheetHeight.set(Math.max(this.PAGE, height ?? this.PAGE));
  }

  readonly overflows = computed(() => this.sheetHeight() > this.PAGE);

  startEdit(): void {
    this.editing.set(true);
  }

  cancelEdit(): void {
    this.editing.set(false);
  }

  resetSelection(): void {
    const result = this.gen.result();
    if (!result) {
      return;
    }
    this.sections.set(result.cv.sections.map((s) => ({ ...s, bullets: [...s.bullets] })));
    this.excluded.set(new Set());
  }

  checkFit(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    this.gen.checkFit(this.form.getRawValue().jd_text).subscribe({
      next: () => this.editing.set(false),
      error: () => {
        /* the error interceptor already shows a toast */
      },
    });
  }

  /** Decided against it. "skipped" is its own pipeline segment and is left
   *  out of the sent count, so it must not be used for one you are pursuing. */
  skip(): void {
    this.save('skipped').subscribe({
      next: (row) => {
        this.toast.ok(`Skipped ${row.company}. No CV was made for it.`);
        this.kept.set(null);
        this.reset();
      },
      error: () => {},
    });
  }

  /** Applying, but the form wants text rather than a file: Wellfound and the
   *  like. Still picks the bullets, because they are what the email and the
   *  answer are written from — it just never renders a page. */
  saveWithoutCv(): void {
    const fit = this.gen.fit();
    if (!fit) {
      return;
    }
    this.save('saved')
      .pipe(
        switchMap((row) =>
          this.gen
            .generate({
              jd_text: this.gen.jdText(),
                application_id: row.id,
            })
            .pipe(map(() => row)),
        ),
      )
      .subscribe({
        next: (row) => {
          this.kept.set(null);
          this.reset();
          this.router.navigate(['/applications', row.id]);
        },
        error: () => {},
      });
  }

  /** Saves the row first so export has something to attach the PDF to. */
  generate(): void {
    const fit = this.gen.fit();
    if (!fit) {
      return;
    }
    const existing = this.gen.applicationId();
    const row = existing ? of({ id: existing }) : this.save('saved');
    row
      .pipe(
        tap((created) => this.gen.applicationId.set(created.id)),
        switchMap((created) =>
          this.gen.generate({
            jd_text: this.gen.jdText(),
            application_id: created.id,
          }),
        ),
      )
      .subscribe({ error: () => {} });
  }

  /** Fixed list so reply rate can be grouped by source later. */
  readonly sources = ['LinkedIn', 'Indeed', 'Company website', 'Job Bank', 'Wellfound', 'Referral', 'Other'];

  // Remembered across postings, since you usually work one job board at a time.
  readonly source = signal(localStorage.getItem('hired.last-source') ?? 'LinkedIn');
  /** Prefilled from ?url=, as Make CV on a Today match row opens it. */
  readonly url = signal(this.query.get('url') ?? '');

  setSource(value: string): void {
    this.source.set(value);
    try {
      localStorage.setItem('hired.last-source', value);
    } catch {
      // Ignore storage errors.
    }
  }

  /** A kept application gets the fit check PATCHed onto it; otherwise a new row. */
  private save(status: 'saved' | 'skipped') {
    const fit = this.gen.fit();
    const kept = this.kept();
    this.gen.saving.set(true);
    const row = {
      company: fit?.parsed_jd.company || kept?.company || 'Unknown',
      role: fit?.parsed_jd.role || kept?.role || 'Unknown',
      jd_text: this.gen.jdText(),
      jd_parsed: fit?.parsed_jd,
      fit_score: fit?.fit.score ?? 0,
      fit_reasoning: fit?.fit.reasoning ?? '',
      gaps: fit?.fit.gaps ?? [],
      // Saved beside the score, so a number can be read against what
      // produced it rather than guessed at months later.
      fit_json: fit?.answer ?? {},
      fit_provider: fit?.provider ?? '',
      fit_model: fit?.model ?? '',
    };
    // A kept application further down the pipeline keeps its status.
    const saved = kept
      ? this.applications
          .patch(kept.id, kept.status === 'saved' ? { ...row, status } : row)
          .pipe(tap((updated) => this.kept.set(updated)))
      : this.applications.create({ ...row, status, source: this.source(), url: this.url().trim() || null });
    return saved.pipe(
      tap(({ duplicates: [same] }) => {
        if (same) this.toast.ok(`Saved, but it looks like #${same.id} ${same.company}, ${same.role} (${same.status}).`);
      }),
      finalize(() => this.gen.saving.set(false)),
    );
  }

  readonly hasVariants = computed(() => (this.profile.value()?.titles.length ?? 0) > 1);

  /** Cycles to the next hand-written title and summary, kept as a pair. */
  nextVariant(): void {
    const profile = this.profile.value();
    const cv = this.gen.result()?.cv;
    if (!profile || !cv || profile.titles.length < 2) {
      return;
    }
    const at = profile.titles.findIndex((title) => title.text === cv.title);
    const next = profile.titles[(at + 1) % profile.titles.length];
    const summary = profile.summaries.find((s) => s.id === next.id);
    this.gen.useVariant(next.text, summary?.text ?? cv.summary);
    this.toast.ok(`Switched to the ${next.id} framing.`);
  }

  export(): void {
    const cv = this.finalCv();
    const id = this.gen.applicationId();
    if (!cv || id === null) {
      return;
    }
    this.gen.export(id, cv).subscribe({
      next: (res) => {
        this.exported.set(true);
        const pages = res.page_count === 1 ? 'one page' : `${res.page_count} pages`;
        this.toast.ok(`Saved ${res.filename}, ${pages}.`);
      },
      error: () => {},
    });
  }

  readonly exported = signal(false);

  /** Ask the model for a fresh selection against the same posting. */
  regenerate(): void {
    const fit = this.gen.fit();
    if (!fit || !this.canRegenerate()) {
      return;
    }
    if (this.edited() && !confirm('This replaces the selection, including your edits. Go ahead?')) {
      return;
    }
    this.gen
      .generate({
        jd_text: this.gen.jdText(),
      })
      // The exported PDF is now older than what is on screen.
      .subscribe({ next: () => this.exported.set(false), error: () => {} });
  }

  readonly applied = signal(false);

  /** What chose the bullets on screen. */
  readonly servedBy = computed(() => {
    const res = this.gen.result() ?? this.gen.fit();
    return res ? describe(res.provider, res.model) : '';
  });

  readonly canRegenerate = computed(
    () => !!this.gen.result() && !this.gen.generating() && !this.gen.exporting() && !this.applied(),
  );

  /** applied_at is stamped once and never overwritten. */
  markApplied(): void {
    const id = this.gen.applicationId();
    if (id === null) {
      return;
    }
    this.applications.patch(id, { status: 'applied' }).subscribe({
      next: () => {
        this.applied.set(true);
        this.kept.set(null);
        this.toast.ok('Marked as applied.');
        this.router.navigate(['/applications', id]);
      },
      error: () => {},
    });
  }

  /** Discard ends the kept flow too: the kept application stays as it was, and
   *  the next posting saves as a new one. */
  discard(): void {
    this.kept.set(null);
    this.reset();
  }

  /** Clear: the kept target stays (see GenerateService.kept). */
  reset(): void {
    this.gen.clear();
    this.form.reset();
    this.editing.set(false);
    this.exported.set(false);
    this.applied.set(false);
  }

  readonly statusClass = statusClass;
  readonly ago = ago;

  readonly scoreTone = scoreTone;
}
