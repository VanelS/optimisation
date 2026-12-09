import { Injectable, computed, inject } from '@angular/core';
import { Role, UserProfileKind } from '../core/models';
import { environment } from '../environments/environment';
import { Authenticate } from './authenticate';

/** Role view of the current user, derived from /me (server is authoritative). */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly auth = inject(Authenticate);

  readonly role = computed<Role>(() => {
    const u = this.auth.currentUser();
    if (u?.role) return u.role;
    // Fallback when the server omits `role`: map the SSO group claims deterministically.
    if (this.auth.hasRoles([environment.ADMIN, 'admin'])) return 'admin';
    if (this.auth.hasRoles([environment.USER_MANAGER, 'manager'])) return 'manager';
    return 'controller';
  });
  readonly canSwitchView = computed(
    () => this.auth.currentUser()?.can_switch_view ?? this.role() !== 'controller',
  );
  readonly profiles = computed<UserProfileKind[]>(() => this.auth.currentUser()?.profiles ?? []);
  readonly isCcc = computed(() => this.profiles().includes('ccc'));
  readonly isDatr = computed(() => this.profiles().includes('datr'));
  readonly isSuperUser = computed(() => this.role() === 'admin');

  hasRole(roles: readonly Role[]): boolean {
    return roles.includes(this.role());
  }
}
