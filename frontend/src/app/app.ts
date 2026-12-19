import { HttpClient, HttpContext, httpResource } from '@angular/common/http';
import { Component, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterOutlet } from '@angular/router';
import { catchError, filter, forkJoin, map, merge, of, switchMap, tap } from 'rxjs';

import { API } from './core/api';

import { AuthService } from './core/auth.service';
import { syncedAgo } from './core/dates';
import { QUIET } from './core/error.interceptor';
import { GmailService } from './core/gmail.service';
import { Badge } from './core/models';
import { HubPage, PAGE_GROUPS } from './core/pages';
import { ProfileService } from './core/profile.service';
import { PaletteService } from './core/palette.service';
import { RunsService } from './core/runs.service';
import { TodayService } from './core/today.service';
import { WorkService, jobState } from './core/work.service';
import { CommandPalette } from './shared/command-palette';
import { Icon } from './shared/icon';
import { PathIcon } from './shared/path-icon';
import { RunLog } from './shared/run-log';
import { ToastHost } from './shared/toast-host';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, Icon, ToastHost, CommandPalette, PathIcon, RunLog],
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
  readonly work = inject(WorkService);
  readonly jobState = jobState;
  private readonly router = inject(Router);

  /** The footer's run log button: a job waiting for its posting first, else the runs. */
  openLog(): void {
    if (this.work.waiting().length) return this.work.open();
    this.work.selectedId.set(null);
    this.runs.open();
  }

  signOut(): void {
    this.badges.set({});
    this.gmail.set(null);
    this.runs.reset();
    this.work.reset();
    this.auth.logout().subscribe(() => this.router.navigate(['/login']));
  }

  readonly groups = PAGE_GROUPS;

  /** The current path, no query or fragment. */
  private readonly path = toSignal(
    this.router.events.pipe(
      filter((event) => event instanceof NavigationEnd),
      map(() => this.router.url.split(/[?#]/)[0]),
    ),
    { initialValue: this.router.url.split(/[?#]/)[0] },
  );

  /** As routerLinkActive (the route or a path under it), unless the page lists its paths:
   *  Jobs is active on Matches and Boards, while Startups has its own item. */
  isActive(page: HubPage): boolean {
    const path = this.path();
    return page.active ? page.active.test(path) : path === page.route || path.startsWith(page.route + '/');
  }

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
  // badge. Refetched after every finished navigation, and when Today changes a row,
  // while the menu shows; no polling.
  readonly badges = signal<Record<string, Badge | undefined>>({});

  private readonly http = inject(HttpClient);
  private readonly gmailApi = inject(GmailService);
  private readonly today = inject(TodayService);

  // The footer's Gmail line, refetched with the badges. Null (not set up, demo's
  // 503, or a failed fetch) hides it.
  readonly gmail = this.gmailApi.latest;
  readonly gmailLine = computed(() => {
    const status = this.gmail();
    if (!status?.set_up) return null;
    if (!status.connected) return { dot: 'bg-line-strong', text: 'Connect Gmail', warn: false };
    if (status.needs_reconnect || status.last_error) return { dot: 'bg-warn', text: 'Gmail sync failed', warn: true };
    if (!status.last_sync) return { dot: 'bg-line-strong', text: 'Gmail not synced yet', warn: false };
    return { dot: 'bg-ok', text: `Gmail synced ${syncedAgo(status.last_sync)}`, warn: false };
  });

  constructor() {
    // Skills for ⌘K and the recent runs, once the menu shows.
    effect(() => {
      if (this.auth.authenticated() && this.profile.exists() === true) {
        this.runs.load();
        this.work.refresh();
      }
    });

    // Growing past md closes the drawer, or <main> would stay inert.
    matchMedia('(min-width: 48rem)').addEventListener('change', () => this.menuOpen.set(false));

    merge(
      this.router.events.pipe(
        filter((event) => event instanceof NavigationEnd),
        tap(() => this.closeMenu(true)),
      ),
      this.today.changed,
    )
      .pipe(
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
