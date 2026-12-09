import { Injectable } from '@angular/core';
import { environment } from '../environments/environment';

/** localStorage wrapper that namespaces keys with `${environment.secret}-`. */
@Injectable({ providedIn: 'root' })
export class LocalStorage {
  getKeyWithHeader(key: string): string {
    return `${environment.secret}-${key}`;
  }
  set(key: string, value: unknown): void {
    try {
      localStorage.setItem(this.getKeyWithHeader(key), JSON.stringify(value));
    } catch {
      /* storage full or disabled: state just won't persist */
    }
  }
  get<T>(key: string): T | null {
    try {
      const raw = localStorage.getItem(this.getKeyWithHeader(key));
      return raw === null ? null : (JSON.parse(raw) as T);
    } catch {
      return null;
    }
  }
  remove(key: string): void {
    localStorage.removeItem(this.getKeyWithHeader(key));
  }
}
