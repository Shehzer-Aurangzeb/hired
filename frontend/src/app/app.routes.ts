import { Routes } from '@angular/router';

import { authGuard, guestGuard } from './core/auth.guard';
import { PAGES } from './core/pages';
import { profileGuard, setupGuard } from './core/profile.guard';

export const routes: Routes = [
  {
    path: 'login',
    title: 'Sign in · hired',
    canActivate: [guestGuard],
    loadComponent: () => import('./features/lock/lock-page').then((m) => m.LockPage),
  },
  {
    path: 'setup',
    title: 'Set up · hired',
    canActivate: [authGuard, setupGuard],
    loadComponent: () =>
      import('./features/onboarding/onboarding-page').then((m) => m.OnboardingPage),
  },
  {
    path: 'today',
    canActivate: [authGuard, profileGuard],
    title: 'Today · hired',
    loadComponent: () => import('./features/today/today-page').then((m) => m.TodayPage),
  },
  {
    path: 'generate',
    canActivate: [authGuard, profileGuard],
    title: 'Generate · hired',
    loadComponent: () => import('./features/generate/generate-page').then((m) => m.GeneratePage),
  },
  {
    path: 'applications',
    canActivate: [authGuard, profileGuard],
    title: 'Applications · hired',
    loadComponent: () =>
      import('./features/applications/applications-page').then((m) => m.ApplicationsPage),
  },
  {
    path: 'applications/:id',
    canActivate: [authGuard, profileGuard],
    title: 'Application · hired',
    loadComponent: () =>
      import('./features/applications/application-detail').then((m) => m.ApplicationDetail),
  },
  {
    path: 'profile',
    canActivate: [authGuard, profileGuard],
    title: 'Profile · hired',
    loadComponent: () => import('./features/profile/profile-page').then((m) => m.ProfilePage),
    // The profile is the only copy of the CV data, so leaving mid-edit asks first.
    canDeactivate: [
      (page: import('./features/profile/profile-page').ProfilePage) => page.confirmLeave(),
    ],
  },
  {
    path: 'open-source',
    canActivate: [authGuard, profileGuard],
    title: 'Open source · hired',
    loadComponent: () => import('./features/open-source/open-source-page').then((m) => m.OpenSourcePage),
  },
  {
    path: 'jobs',
    canActivate: [authGuard, profileGuard],
    title: 'Jobs · hired',
    loadComponent: () => import('./features/jobs/jobs-page').then((m) => m.JobsPage),
  },
  { path: 'startups', redirectTo: 'jobs/startups' },
  {
    path: 'jobs/startups',
    canActivate: [authGuard, profileGuard],
    title: 'Startups · hired',
    data: { tab: 'startups' },
    loadComponent: () => import('./features/jobs/jobs-page').then((m) => m.JobsPage),
  },
  {
    path: 'jobs/boards',
    canActivate: [authGuard, profileGuard],
    title: 'Boards · hired',
    data: { tab: 'boards' },
    loadComponent: () => import('./features/jobs/jobs-page').then((m) => m.JobsPage),
  },
  {
    path: 'events',
    canActivate: [authGuard, profileGuard],
    title: 'Events · hired',
    loadComponent: () => import('./features/events/events-page').then((m) => m.EventsPage),
  },
  {
    path: 'interviews',
    canActivate: [authGuard, profileGuard],
    title: 'Interviews · hired',
    loadComponent: () => import('./features/interviews/interviews-page').then((m) => m.InterviewsPage),
  },
  {
    path: 'outreach',
    canActivate: [authGuard, profileGuard],
    title: 'Outreach · hired',
    loadComponent: () => import('./features/outreach/outreach-page').then((m) => m.OutreachPage),
  },
  {
    path: 'skills',
    canActivate: [authGuard, profileGuard],
    title: 'Skills · hired',
    loadComponent: () => import('./features/skills/skills-page').then((m) => m.SkillsPage),
  },
  {
    path: 'settings',
    canActivate: [authGuard, profileGuard],
    title: 'Settings · hired',
    loadComponent: () => import('./features/settings/settings-page').then((m) => m.SettingsPage),
  },
  // Hub pages not built yet share one placeholder that shows their name.
  ...PAGES.filter((page) => page.placeholder).map((page) => ({
    path: page.route.slice(1),
    canActivate: [authGuard, profileGuard],
    title: `${page.label} · hired`,
    data: { label: page.label },
    loadComponent: () =>
      import('./features/placeholder/placeholder-page').then((m) => m.PlaceholderPage),
  })),
  { path: '', pathMatch: 'full', redirectTo: 'today' },
  { path: '**', redirectTo: 'today' },
];
