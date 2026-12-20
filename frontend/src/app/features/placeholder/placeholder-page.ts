import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';

// One quiet page for every hub page whose feature hasn't shipped, so the menu
// never leads nowhere. The route's data carries the page's label.
@Component({
  selector: 'app-placeholder-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="mx-auto max-w-xl p-6">
      <h1 class="mb-1 text-lg font-semibold">{{ label }}</h1>
      <p class="text-fg-muted text-[13px]">Nothing here yet. This page is on its way.</p>
    </div>
  `,
})
export class PlaceholderPage {
  readonly label: string = inject(ActivatedRoute).snapshot.data['label'];
}
