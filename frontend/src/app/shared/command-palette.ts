import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';

import { PAGES } from '../core/pages';
import { PaletteEntry, PaletteService } from '../core/palette.service';
import { Icon } from './icon';
import { PathIcon } from './path-icon';

const MAC = /Mac|iPhone|iPad/.test(navigator.userAgent);

@Component({
  selector: 'app-command-palette',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon, PathIcon],
  host: { '(document:keydown)': 'shortcut($event)' },
  template: `
    <!-- Padding sits on the inner div, so a press and release on the dialog itself
         is a click on the backdrop. The native dialog puts focus back on close. -->
    <dialog
      #dialog
      class="palette"
      aria-label="Command palette"
      (close)="palette.close()"
      (mousedown)="pressedBackdrop = $event.target === dialog"
      (click)="pressedBackdrop && $event.target === dialog && dialog.close()"
    >
      <div class="border-line flex items-center gap-2.5 border-b px-4">
        <span class="text-fg-subtle"><app-icon name="search" [size]="16" /></span>
        <input
          #input
          type="text"
          role="combobox"
          aria-label="Search pages"
          [attr.aria-expanded]="items().length > 0"
          aria-controls="palette-list"
          aria-autocomplete="list"
          [attr.aria-activedescendant]="activeItem() ? optionId(active()) : null"
          autocomplete="off"
          spellcheck="false"
          placeholder="Search pages"
          class="placeholder:text-fg-subtle h-12 min-w-0 flex-1 bg-transparent text-[14px] outline-none"
          [value]="query()"
          (input)="filter(input.value)"
          (keydown)="key($event)"
        />
      </div>

      <!-- mousedown is cancelled so a click on a result keeps focus in the search box. -->
      <div
        id="palette-list"
        role="listbox"
        aria-label="Results"
        class="flex min-h-0 flex-col gap-3 overflow-y-auto p-2"
        (mousedown)="$event.preventDefault()"
      >
        @for (group of groups(); track group.label) {
          <div role="group" [attr.aria-labelledby]="'palette-group-' + group.label" class="flex flex-col gap-px">
            <span [id]="'palette-group-' + group.label" class="nav-group-label pt-1">{{ group.label }}</span>
            @for (item of group.items; track item.key) {
              @let index = items().indexOf(item);
              <div
                role="option"
                [id]="optionId(index)"
                [attr.aria-selected]="index === active()"
                class="nav-item cursor-pointer"
                [class.active]="index === active()"
                (mousemove)="active.set(index)"
                (click)="pick(item)"
              >
                <app-path-icon [d]="item.icon" />
                {{ item.label }}
              </div>
            }
          </div>
        }
      </div>

      <p role="status" class="text-fg-subtle px-4 text-[13px]" [class.pb-4]="!items().length">
        @if (!items().length) {
          No matches
        }
      </p>
    </dialog>
  `,
})
export class CommandPalette {
  protected readonly palette = inject(PaletteService);
  private readonly router = inject(Router);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly input = viewChild.required<ElementRef<HTMLInputElement>>('input');

  readonly query = signal('');
  readonly active = signal(0);
  pressedBackdrop = false;

  private readonly pages: PaletteEntry[] = PAGES.filter((p) => !p.soon).map((p) => ({
    key: p.key,
    label: p.label,
    icon: p.icon,
    run: () => this.router.navigateByUrl(p.route),
  }));

  readonly groups = computed(() => {
    const q = this.query().trim().toLowerCase();
    const match = (e: PaletteEntry) => e.label.toLowerCase().includes(q);
    return [
      { label: 'Pages', items: this.pages.filter(match) },
      { label: 'Run', items: this.palette.runs().filter(match) },
    ].filter((g) => g.items.length);
  });
  readonly items = computed(() => this.groups().flatMap((g) => g.items));
  readonly activeItem = computed(() => this.items()[this.active()]);

  constructor() {
    effect(() => {
      const dialog = this.dialog().nativeElement;
      if (!this.palette.isOpen() || dialog.open) return;
      this.filter('');
      dialog.showModal();
      this.input().nativeElement.focus();
    });
    // Signing out (or a 401) removes the palette without a close event.
    inject(DestroyRef).onDestroy(() => this.palette.close());
  }

  // ⌘K on a Mac (Ctrl+K there is a text-field key), Ctrl+K elsewhere.
  shortcut(event: KeyboardEvent): void {
    if (event.isComposing || event.key.toLowerCase() !== 'k') return;
    if (MAC ? event.metaKey : event.ctrlKey) {
      event.preventDefault();
      this.palette.open();
    }
  }

  // By position, so a Run entry sharing a page's key can't duplicate an id.
  optionId(index: number): string {
    return 'palette-option-' + index;
  }

  filter(value: string): void {
    this.query.set(value);
    this.active.set(0);
  }

  key(event: KeyboardEvent): void {
    if (event.isComposing) return;
    const count = this.items().length;
    if (event.key === 'Enter') {
      event.preventDefault();
      const item = this.activeItem();
      if (item) this.pick(item);
    } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && count) {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      this.active.update((i) => (i + step + count) % count);
      document.getElementById(this.optionId(this.active()))?.scrollIntoView({ block: 'nearest' });
    }
  }

  pick(item: PaletteEntry): void {
    this.dialog().nativeElement.close();
    item.run();
  }
}
