import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Observable, tap } from 'rxjs';
import { MeResponse } from '../core/models';
import { environment } from '../environments/environment';
import { LocalStorage } from './local-storage';

const USER_KEY = 'userInfo';

/** Source of truth for the signed-in user. Tokens never reach the front (HttpOnly session cookie). */
@Injectable({ providedIn: 'root' })
export class Authenticate {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly storage = inject(LocalStorage);

  readonly currentUser = signal<MeResponse | null>(this.storage.get<MeResponse>(USER_KEY));
  readonly isLoggedIn = computed(() => this.currentUser() !== null);
  readonly fullname = computed(() => {
    const u = this.currentUser();
    if (!u) return '';
    if (u.name) return u.name;
    const full = [u.given_name, u.family_name].filter(Boolean).join(' ');
    return full || u.email || u.sub || '';
  });

  /** Full-page navigation to the back-end OIDC entry point. */
  login(): void {
    if (environment.mock) {
      void this.router.navigateByUrl('/sso');
      return;
    }
    window.location.href = `${environment.apiUrl}/login`;
  }

  me<T extends MeResponse = MeResponse>(): Observable<T> {
    return this.http.get<T>(`${environment.apiUrl}/me`).pipe(tap((u) => this.setUserInfo(u)));
  }

  logout(): void {
    this.clearUserInfo();
    const done = () => void this.router.navigateByUrl('/login');
    this.http.post(`${environment.apiUrl}/logout`, {}).subscribe({ next: done, error: done });
  }

  setUserInfo(user: MeResponse): void {
    this.currentUser.set(user);
    this.storage.set(USER_KEY, user);
  }
  getUser(): MeResponse | null {
    return this.currentUser();
  }
  clearUserInfo(): void {
    this.currentUser.set(null);
    this.storage.remove(USER_KEY);
  }
  isAuthorized(): boolean {
    return this.isLoggedIn();
  }

  /** True if the server role or one of the SSO group claims is in `roles`. */
  hasRoles(roles: readonly string[]): boolean {
    const u = this.currentUser();
    if (!u) return false;
    const claim = u['MyCompany-PrflFedrIden'];
    const owned = new Set<string>([...(Array.isArray(claim) ? claim : claim ? [claim] : []), u.role ?? '']);
    return roles.some((r) => owned.has(r));
  }
}
