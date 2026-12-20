import { ChangeDetectionStrategy, Component, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { catchError, map, of, switchMap } from 'rxjs';

import {
  InterviewCard,
  InterviewDetail,
  InterviewEdit,
  InterviewsPage as Page,
  InterviewsService,
} from '../../core/interviews.service';
import { day } from '../../core/dates';
import { ReplyService } from '../../core/reply.service';
import { RunsService } from '../../core/runs.service';
import { Icon } from '../../shared/icon';
import { RunButton } from '../../shared/run-button';

/** What the right-side drawer shows. */
type Drawer = 'sheet' | 'stories' | 'platforms';

/** The Edit form's state, while editing. */
interface Draft {
  stages: string[];
  current: number | null;
  when: 'date' | 'time pending' | 'not booked';
  date: string;
  prep: { id?: number; text: string }[];
}

/**
 * Interviews: a card per active interview process with its countdown chip, a
 * quiet Closed list, and the selected process's detail (Interviews artboard).
 * `?p=<id>` selects a process; the first card is selected otherwise.
 */
@Component({
  selector: 'app-interviews-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, RunButton],
  templateUrl: './interviews-page.html',
})
export class InterviewsPage {
  private readonly interviews = inject(InterviewsService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly runs = inject(RunsService);
  private readonly running = computed(() => this.runs.running().some((run) => run.skill === 'interview-prep'));

  readonly page = signal<Page | null>(null);
  readonly failed = signal(false);
  private readonly asked = toSignal(this.route.queryParamMap.pipe(map((q) => Number(q.get('p')) || null)));

  /** The process shown: ?p= when it's on the page, else the first card. */
  readonly selected = computed(() => {
    const p = this.page();
    if (!p) return null;
    const all = [...p.active, ...p.closed];
    return all.find((c) => c.id === this.asked())?.id ?? all[0]?.id ?? null;
  });

  /** Bumped after a save or a tick, to fetch the detail again. */
  private readonly version = signal(0);
  private readonly wanted = computed(() => ({ id: this.selected(), v: this.version() }));

  /** switchMap drops a slower earlier request, so the detail always matches the selection. */
  private readonly fetched = toSignal(
    toObservable(this.wanted).pipe(
      switchMap(({ id }) =>
        id === null ? of(null) : this.interviews.detail(id).pipe(catchError(() => of('failed' as const))),
      ),
    ),
  );
  readonly detail = computed<InterviewDetail | null>(() => {
    const d = this.fetched();
    return d && d !== 'failed' ? d : null;
  });
  readonly detailFailed = computed(() => this.fetched() === 'failed');

  readonly drawer = signal<Drawer | null>(null);
  readonly bankTabs = [
    { id: 'stories', label: 'Stories' },
    { id: 'platforms', label: 'Platforms' },
  ] as const;
  /** The drawer's title and sections; null while loading. A sheet is one untitled section. */
  readonly drawerTitle = signal('');
  readonly sections = signal<{ heading: string; body: string }[] | null>(null);
  readonly drawerFailed = signal(false);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('drawerDialog');

  constructor() {
    this.load();
    // The native dialog closes on Escape and fires (close), which clears drawer.
    effect(() => {
      const dialog = this.dialog().nativeElement;
      if (this.drawer() && !dialog.open) dialog.showModal();
      if (!this.drawer() && dialog.open) dialog.close();
    });
    // Another process shown (a click, ?p=, back): its forms close.
    effect(() => {
      this.selected();
      this.draft.set(null);
      this.logging.set(null);
    });
    // An interview-prep run just ended and may have written through cli.py: reload.
    let was = false;
    effect(() => {
      const now = this.running();
      if (was && !now) {
        this.load();
        this.version.update((v) => v + 1);
      }
      was = now;
    });
  }

  openSheet(d: InterviewDetail): void {
    const opened = this.show('sheet', 'Answer sheet');
    this.interviews.sheet(d.id).subscribe({
      next: (s) => {
        if (!opened()) return;
        this.drawerTitle.set(s.file);
        this.sections.set([{ heading: '', body: s.text }]);
      },
      error: () => opened() && this.drawerFailed.set(true),
    });
  }

  openBank(which: 'stories' | 'platforms'): void {
    const opened = this.show(which, which === 'stories' ? 'Story bank' : 'Platforms');
    const list =
      which === 'stories'
        ? this.interviews.stories().pipe(map((s) => s.map((x) => ({ heading: x.title, body: x.body }))))
        : this.interviews.platforms().pipe(map((s) => s.map((x) => ({ heading: x.name, body: x.body }))));
    list.subscribe({
      // A quick switch between the tabs: only the current one's answer lands.
      next: (items) => opened() && this.sections.set(items),
      error: () => opened() && this.drawerFailed.set(true),
    });
  }

  private opens = 0;

  /** Opens the drawer empty. The returned check is false once the drawer
   * closed or opened again, so a late response is dropped. */
  private show(drawer: Drawer, title: string): () => boolean {
    const n = ++this.opens;
    this.drawer.set(drawer);
    this.drawerTitle.set(title);
    this.sections.set(null);
    this.drawerFailed.set(false);
    return () => this.opens === n && this.drawer() !== null;
  }

  load(): void {
    this.interviews.get().subscribe({
      next: (page) => {
        this.failed.set(false);
        this.page.set(page);
      },
      error: () => this.failed.set(true),
    });
  }

  select(card: InterviewCard): void {
    this.router.navigate([], { queryParams: { p: card.id }, replaceUrl: true });
  }

  /** Stage i of the track: done dark, current orange, later gray. */
  bar(d: InterviewDetail, i: number): string {
    if (d.current === null || i > d.current) return 'bg-line';
    return i === d.current ? 'bg-accent' : 'bg-ink';
  }

  /** Non-null while the Edit form is open. */
  readonly draft = signal<Draft | null>(null);
  readonly saving = signal(false);

  edit(d: InterviewDetail): void {
    this.logging.set(null);
    this.draft.set({
      stages: [...d.stages],
      current: d.current,
      when: d.next_date ? 'date' : d.next_label,
      date: d.next_date ?? '',
      prep: d.prep.map(({ id, text }) => ({ id, text })),
    });
  }

  private change(fn: (f: Draft) => Partial<Draft>): void {
    this.draft.update((f) => f && { ...f, ...fn(f) });
  }

  setStage(i: number, text: string): void {
    this.change((f) => ({ stages: f.stages.map((s, j) => (j === i ? text : s)) }));
  }

  addStage(): void {
    this.change((f) => ({ stages: [...f.stages, ''] }));
  }

  setCurrent(value: string): void {
    this.change(() => ({ current: value === '' ? null : Number(value) }));
  }

  setWhen(when: Draft['when']): void {
    this.change(() => ({ when }));
  }

  setDate(date: string): void {
    this.change(() => ({ when: 'date', date }));
  }

  setPrep(i: number, text: string): void {
    this.change((f) => ({ prep: f.prep.map((p, j) => (j === i ? { ...p, text } : p)) }));
  }

  addPrep(): void {
    this.change((f) => ({ prep: [...f.prep, { text: '' }] }));
  }

  removePrep(i: number): void {
    this.change((f) => ({ prep: f.prep.filter((_, j) => j !== i) }));
  }

  /** Removing a stage keeps the current one pointing at the same label, or clears it. */
  removeStage(i: number): void {
    this.change((f) => ({
      stages: f.stages.filter((_, j) => j !== i),
      current: f.current === null || f.current === i ? null : f.current > i ? f.current - 1 : f.current,
    }));
  }

  save(d: InterviewDetail, f: Draft): void {
    // Blank rows are dropped; the current stage follows its label.
    const kept = f.stages.map((s, i) => [s.trim(), i] as const).filter(([s]) => s);
    const current = kept.findIndex(([, i]) => i === f.current);
    const body: InterviewEdit = {
      stages: kept.map(([s]) => s),
      current: current < 0 ? null : current,
      prep: f.prep.map((p) => ({ ...p, text: p.text.trim() })).filter((p) => p.text),
      ...(f.when === 'date' ? { next_date: f.date } : { next_label: f.when }),
    };
    this.saving.set(true);
    this.interviews.edit(d.id, body).subscribe({
      next: () => {
        this.saving.set(false);
        this.draft.set(null);
        this.version.update((v) => v + 1);
        // The save can re-sort the cards; pin the selection so it doesn't fall to the first one.
        this.router.navigate([], { queryParams: { p: d.id }, replaceUrl: true });
        this.load();
      },
      error: () => this.saving.set(false), // the error toast says why
    });
  }

  /** Non-null while the Log what was asked form is open. */
  readonly logging = signal<{ text: string; on: string } | null>(null);

  readonly day = day;
  /** Open in Gmail (read-only: nothing is ever sent from here). */
  readonly reply = inject(ReplyService);

  /** "Dec 15" (with the year when not this year): the day a mail arrived, in local time. */
  mailDay(iso: string): string {
    const d = new Date(iso);
    const year = d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
    return d.toLocaleDateString('en', { month: 'short', day: 'numeric', year });
  }

  startLog(): void {
    this.draft.set(null);
    this.logging.set({ text: '', on: new Date().toLocaleDateString('en-CA') }); // today, YYYY-MM-DD
  }

  saveLog(d: InterviewDetail, f: { text: string; on: string }): void {
    this.saving.set(true);
    this.interviews.logAsked(d.id, f.text, f.on).subscribe({
      next: () => {
        this.saving.set(false);
        this.logging.set(null);
        this.version.update((v) => v + 1);
      },
      error: () => this.saving.set(false), // the error toast says why
    });
  }

  tick(d: InterviewDetail, itemId: number, box: HTMLInputElement): void {
    const done = box.checked;
    this.interviews.tick(d.id, itemId, done).subscribe({
      next: () => this.version.update((v) => v + 1),
      // The binding still holds the saved value, so it won't rewrite the box: put it back here.
      error: () => (box.checked = !done),
    });
  }
}
