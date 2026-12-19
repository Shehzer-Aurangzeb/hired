import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';

import { ApplicationsService } from '../../core/applications.service';
import { Application, PostingInfo } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { Icon } from '../../shared/icon';

/** The scalar facts, in the order they are shown and edited. */
const FACTS: { key: keyof PostingInfo; label: string; hint: string }[] = [
  { key: 'pay', label: 'Pay', hint: 'CAD 90-120k a year' },
  { key: 'work_mode', label: 'Work mode and place', hint: 'Hybrid, 2 days a week in Montreal' },
  { key: 'hours', label: 'Hours', hint: 'Full-time, part-time, contract' },
  { key: 'years', label: 'Years asked', hint: '2-4' },
  { key: 'posted', label: 'Posted', hint: '2026-12-02' },
  { key: 'seen_on', label: 'Seen on', hint: 'LinkedIn, Wellfound, the company site' },
  { key: 'company', label: 'Company', hint: 'Size, stage, what they make' },
  { key: 'recruiter', label: 'Recruiter / poster', hint: 'A name from the posting' },
];

/** A string[] field is edited as text: stack by commas, the others one per line. */
type Draft = Record<string, string>;

@Component({
  selector: 'app-posting-info',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  templateUrl: './posting-info.html',
})
export class PostingInfoCard {
  private readonly api = inject(ApplicationsService);
  private readonly toast = inject(ToastService);

  readonly application = input.required<Application>();
  /** The saved row, so the page keeps its copy in step without a refetch. */
  readonly updated = output<Application>();

  readonly facts = FACTS;
  readonly editing = signal(false);
  readonly saving = signal(false);
  readonly draft = signal<Draft>({});

  readonly info = computed(() => this.application().info ?? {});

  /** Which facts show as tiles: the four that decide whether to apply lead. */
  /** Each headline fact gets its own colour so the four read apart at a glance. */
  readonly tint: Record<string, { box: string; label: string }> = {
    pay: { box: 'bg-ok-soft/70', label: 'text-ok' },
    work_mode: { box: 'bg-info-soft/70', label: 'text-info' },
    hours: { box: 'bg-surface', label: 'text-fg-muted' },
    years: { box: 'bg-warn-soft/70', label: 'text-warn' },
  };

  /** Pay goes red when the posting says unpaid. */
  tintOf(key: string): { box: string; label: string } {
    return key === 'pay' && this.application().fit_json?.unpaid
      ? { box: 'bg-danger-soft', label: 'text-danger' }
      : this.tint[key];
  }

  readonly lead = computed(() => FACTS.slice(0, 4));
  readonly meta = computed(() => FACTS.slice(4));

  /** A blank info means the row predates the sections; its notes are all there is. */
  readonly empty = computed(() => {
    const i = this.info();
    return !Object.values(i).some((v) => (Array.isArray(v) ? v.length : !!v));
  });

  value(key: keyof PostingInfo): string {
    const v = this.info()[key];
    return typeof v === 'string' ? v : '';
  }

  isLink(text: string): boolean {
    return /^https?:\/\/\S+$/.test(text.trim());
  }

  /** The apply line may be prose with a URL in it; find that URL. */
  linkIn(text: string): string | null {
    return /https?:\/\/[^\s)]+/.exec(text)?.[0] ?? null;
  }

  edit(): void {
    const i = this.info();
    const draft: Draft = {};
    for (const f of FACTS) {
      draft[f.key] = this.value(f.key);
    }
    draft['confirmed'] = this.value('confirmed');
    draft['apply'] = this.value('apply');
    draft['angle'] = this.value('angle');
    draft['stack'] = (i.stack ?? []).join(', ');
    draft['interview'] = (i.interview ?? []).join('\n');
    draft['flags'] = (i.flags ?? []).join('\n');
    this.draft.set(draft);
    this.editing.set(true);
  }

  set(key: string, value: string): void {
    this.draft.update((d) => ({ ...d, [key]: value }));
  }

  cancel(): void {
    this.editing.set(false);
  }

  save(): void {
    const d = this.draft();
    const lines = (text: string) =>
      text
        .split('\n')
        .map((x) => x.trim())
        .filter(Boolean);
    const info: Partial<PostingInfo> = {
      ...Object.fromEntries(
        [...FACTS.map((f) => f.key), 'confirmed', 'apply', 'angle'].map((k) => [k, (d[k] ?? '').trim()]),
      ),
      stack: (d['stack'] ?? '')
        .split(',')
        .map((x) => x.trim())
        .filter(Boolean),
      interview: lines(d['interview'] ?? ''),
      flags: lines(d['flags'] ?? ''),
    };
    this.saving.set(true);
    this.api.patch(this.application().id, { info }).subscribe({
      next: (row) => {
        this.updated.emit(row);
        this.saving.set(false);
        this.editing.set(false);
        this.toast.ok('Posting details saved.');
      },
      error: () => this.saving.set(false),
    });
  }
}
