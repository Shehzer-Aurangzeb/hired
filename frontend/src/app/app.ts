import { HttpClient, HttpContext, httpResource } from '@angular/common/http';
import { Component, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { catchError, filter, forkJoin, of, switchMap, tap } from 'rxjs';

import { API } from './core/api';

import { AuthService } from './core/auth.service';
import { ago } from './core/dates';
import { QUIET } from './core/error.interceptor';
import { GmailService } from './core/gmail.service';
import { Badge } from './core/models';
import { PAGE_GROUPS } from './core/pages';
import { ProfileService } from './core/profile.service';
import { PaletteService } from './core/palette.service';
import { RunsService } from './core/runs.service';
import { CommandPalette } from './shared/command-palette';
import { Icon } from './shared/icon';
import { PathIcon } from './shared/path-icon';
import { RunLog } from './shared/run-log';
import { ToastHost } from './shared/toast-host';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Icon, ToastHost, CommandPalette, PathIcon, RunLog],
  templateUrl: './app.html',
})
export class App {
  readonly auth = inject(AuthService);

  // Unprotected and fetched once: the banner has to be up before sign-in, since
  // the sign-in page is where you first wonder which instance you are looking at.
  private readonly mode = httpResource<{ demo: boolean }>(() => `${API}/api/demo`);
  readonly demo = computed(() => this.mode.value()?.demo === true);

  readonly profile = inject(ProfileService);
  readonly palette = inject(PaletteService);
  readonly runs = inject(RunsService);
  private readonly router = inject(Router);

  signOut(): void {
    this.badges.set({});
    this.gmail.set(null);
    this.runs.reset();
    this.auth.logout().subscribe(() => this.router.navigate(['/login']));
  }

  readonly groups = PAGE_GROUPS;

  // Below md the menu is a drawer. Open, it makes <main> inert, so focus stays
  // in the drawer or the top bar. Esc and the scrim close it and focus the menu
  // button; any navigation (a menu link, the palette, sign-out, a 401) closes it
  // and focuses the page.
  readonly menuOpen = signal(false);
  private readonly nav = viewChild<ElementRef<HTMLElement>>('nav');
  private readonly menuButton = viewChild<ElementRef<HTMLButtonElement>>('menuButton');

  openMenu(): void {
    this.menuOpen.set(true);
    // The nav is display:none until the class lands, so focus it after render.
    setTimeout(() => this.nav()?.nativeElement.querySelector<HTMLElement>('a, button')?.focus());
  }

  closeMenu(focusPage = false): void {
    if (!this.menuOpen()) return;
    this.menuOpen.set(false);
    // <main> is inert until the next render, so focus it after.
    if (focusPage) setTimeout(() => document.getElementById('main')?.focus());
    else this.menuButton()?.nativeElement.focus();
  }

  // Badge counts by page key. A page with no entry, or a count of 0, shows no
  // badge. Refetched after every finished navigation while the menu shows; no polling.
  readonly badges = signal<Record<string, Badge | undefined>>({});

  private readonly http = inject(HttpClient);
  private readonly gmailApi = inject(GmailService);

  // The footer's Gmail line, refetched with the badges. Null (not set up, demo's
  // 503, or a failed fetch) hides it.
  readonly gmail = this.gmailApi.latest;
  readonly gmailLine = computed(() => {
    const status = this.gmail();
    if (!status?.set_up) return null;
    if (!status.connected) return { dot: 'bg-line-strong', text: 'Connect Gmail', warn: false };
    if (status.needs_reconnect || status.last_error) return { dot: 'bg-warn', text: 'Gmail sync failed', warn: true };
    if (!status.last_sync) return { dot: 'bg-line-strong', text: 'Gmail not synced yet', warn: false };
    const minutes = Math.floor((Date.now() - Date.parse(status.last_sync)) / 60_000);
    const when = minutes < 1 ? 'just now' : minutes < 60 ? `${minutes} min ago` : ago(status.last_sync);
    return { dot: 'bg-ok', text: `Gmail synced ${when}`, warn: false };
  });

  constructor() {
    // Skills for ⌘K and the recent runs, once the menu shows.
    effect(() => {
      if (this.auth.authenticated() && this.profile.exists() === true) this.runs.load();
    });

    // Growing past md closes the drawer, or <main> would stay inert.
    matchMedia('(min-width: 48rem)').addEventListener('change', () => this.menuOpen.set(false));

    this.router.events
      .pipe(
        filter((event) => event instanceof NavigationEnd),
        tap(() => this.closeMenu(true)),
        filter(() => this.auth.authenticated() && this.profile.exists() === true),
        // A failed fetch keeps the last badges, without a toast.
        switchMap(() =>
          forkJoin({
            counts: this.http
              .get<Record<string, Badge>>(`${API}/api/nav/counts`, {
                context: new HttpContext().set(QUIET, true),
              })
              .pipe(catchError(() => of(null))),
            gmail: this.gmailApi.status().pipe(catchError(() => of(null))),
          }),
        ),
        takeUntilDestroyed(),
      )
      .subscribe(({ counts, gmail }) => {
        if (counts) this.badges.set(counts);
        this.gmail.set(gmail);
      });
  }
}
