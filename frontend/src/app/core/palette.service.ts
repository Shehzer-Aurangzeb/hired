import { Injectable, signal } from '@angular/core';

/** One palette result. `key` must be unique across groups; it becomes the option id. */
export interface PaletteEntry {
  key: string;
  label: string;
  icon: string; // one 24x24 stroked path, like a hub page icon
  run: () => void;
}

/** Opens the ⌘K palette from anywhere, and holds the "Run" entries feature 03 fills. */
@Injectable({ providedIn: 'root' })
export class PaletteService {
  private readonly openState = signal(false);
  readonly isOpen = this.openState.asReadonly();
  readonly runs = signal<PaletteEntry[]>([]);

  open(): void {
    this.openState.set(true);
  }

  close(): void {
    this.openState.set(false);
  }
}
