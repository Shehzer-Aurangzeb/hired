// The hub pages, in menu order. The side menu and the ⌘K palette both read
// this, so the two can't drift. A key matches the page's key in the badge
// counts. Icons are one 24x24 stroked path each, as the Nav artboard draws them.
export interface HubPage {
  key: string;
  label: string;
  route: string; // empty for a soon page: it has no route
  icon: string;
  group: string; // empty for the unlabelled top group
  soon?: boolean;
  placeholder?: boolean; // served by the shared placeholder until its feature ships
}

export const PAGES: readonly HubPage[] = [
  { key: 'today', label: 'Today', route: '/today', icon: 'M4 5h16v14H4zM4 10h16', group: '', placeholder: true },

  { key: 'jobs', label: 'Jobs', route: '/jobs', icon: 'M4 8h16v11H4zM9 8V5h6v3', group: 'Find', placeholder: true },
  { key: 'startups', label: 'Startups', route: '/startups', icon: 'M5 19l4-12 3 7 3-4 4 9', group: 'Find', placeholder: true },
  { key: 'events', label: 'Events', route: '/events', icon: 'M5 5h14v15H5zM5 10h14M9 3v4M15 3v4', group: 'Find', placeholder: true },

  { key: 'applications', label: 'Applications', route: '/applications', icon: 'M7 3h7l4 4v14H7zM14 3v4h4', group: 'Pipeline' },
  { key: 'new-cv', label: 'New CV', route: '/generate', icon: 'M7 3h7l4 4v14H7zM12 11v6M9 14h6', group: 'Pipeline' },
  { key: 'interviews', label: 'Interviews', route: '/interviews', icon: 'M5 5h14v10H9l-4 4z', group: 'Pipeline', placeholder: true },
  { key: 'outreach', label: 'Outreach', route: '/outreach', icon: 'M4 12l16-7-6 16-3-6z', group: 'Pipeline', placeholder: true },

  { key: 'oss', label: 'Open source', route: '/open-source', icon: 'M9 7l-5 5 5 5M15 7l5 5-5 5', group: 'Grow', placeholder: true },
  { key: 'learning', label: 'Learning', route: '', icon: 'M12 3v18M5 8l7-5 7 5M5 16l7 5 7-5', group: 'Grow', soon: true },

  { key: 'profile', label: 'Profile', route: '/profile', icon: 'M12 12a4 4 0 100-8 4 4 0 000 8zM5 21c1-4 3.5-6 7-6s6 2 7 6', group: 'You' },
  { key: 'skills', label: 'Skills', route: '/skills', icon: 'M5 7h14M5 12h14M5 17h9', group: 'You', placeholder: true },
  { key: 'settings', label: 'Settings', route: '/settings', icon: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4', group: 'You' },
];

/** PAGES split into its menu groups, in order. */
export const PAGE_GROUPS = PAGES.reduce<{ label: string; pages: HubPage[] }[]>((groups, page) => {
  const last = groups.at(-1);
  if (last?.label === page.group) last.pages.push(page);
  else groups.push({ label: page.group, pages: [page] });
  return groups;
}, []);
