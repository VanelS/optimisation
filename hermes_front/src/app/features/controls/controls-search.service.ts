import { Injectable, signal } from '@angular/core';

/** Shared between the topbar search box (on /controls) and the controls list. */
@Injectable({ providedIn: 'root' })
export class ControlsSearchService {
  readonly query = signal('');
  reset(): void {
    this.query.set('');
  }
}
