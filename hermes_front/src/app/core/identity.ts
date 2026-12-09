import { Injectable, computed, inject } from '@angular/core';
import { Authenticate } from '../services/authenticate';

/** Default author name for judgements and comments. */
@Injectable({ providedIn: 'root' })
export class Identity {
  private readonly auth = inject(Authenticate);
  readonly author = computed(() => this.auth.fullname());
}
