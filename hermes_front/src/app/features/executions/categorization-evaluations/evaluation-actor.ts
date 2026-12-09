import { Signal, computed, inject } from '@angular/core';
import { AuthService } from '../../../services/auth.service';
import { Authenticate } from '../../../services/authenticate';
import { Actor } from './categorization-evaluation-logic';

/** Signed-in user as the evaluation rules see them. The server re-checks every right. */
export function injectActor(): Signal<Actor> {
  const auth = inject(AuthService);
  const session = inject(Authenticate);
  return computed(() => {
    const u = session.currentUser();
    return { isCcc: auth.isCcc(), isDatr: auth.isDatr(), id: u?.email ?? u?.sub ?? null };
  });
}
