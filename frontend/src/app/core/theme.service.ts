import { Injectable, signal } from '@angular/core';

export type Theme = 'system' | 'light' | 'dark';

/** Same key as the inline script in index.html, which applies it before first paint. */
const KEY = 'hired.theme';

/** System is no class: the CSS media query follows macOS on its own. */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly theme = signal<Theme>(read());

  set(theme: Theme): void {
    this.theme.set(theme);
    const root = document.documentElement.classList;
    root.remove('light', 'dark');
    if (theme !== 'system') root.add(theme);
    try {
      if (theme === 'system') localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, theme);
    } catch {
      // Storage blocked: the choice holds for this visit only.
    }
  }
}

function read(): Theme {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === 'light' || saved === 'dark' ? saved : 'system';
  } catch {
    return 'system';
  }
}
