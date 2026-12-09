import { ChangeDetectionStrategy, Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { EMPTY, catchError, forkJoin, map, of, switchMap } from 'rxjs';
import { AUTHENTICATED_ROLES } from '../../app.routes';
import { Authenticate } from '../../services/authenticate';
import { DraftRegistry } from '../../services/draft-registry';
import { DRAFT_ROUTES, getDraftRoute, isResumableType } from '../../services/draft-routes';
import { EncryptedDraftStore } from '../../services/encrypted-draft-store';
import { clearReturnUrl, getReturnUrl } from '../../services/navigation-url';
import { DraftSummary, SessionApi } from '../../services/session-api.service';
import { SessionCoordinator } from '../../services/session-coordinator';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { HermesMarkComponent } from '../../shared/hermes-mark.component';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';

type View = 'checking' | 'drafts' | 'error';

/** Post-login landing: checks the user, then offers to resume drafts saved when a session locked. */
@Component({
  selector: 'app-sso',
  imports: [TranslatePipe, HermesMarkComponent, IconComponent, SpinnerComponent, ...FORMAT_PIPES],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './sso.html',
  styleUrl: './sso.scss',
})
export class Sso {
  private readonly auth = inject(Authenticate);
  private readonly api = inject(SessionApi);
  private readonly session = inject(SessionCoordinator);
  private readonly registry = inject(DraftRegistry);
  private readonly store = inject(EncryptedDraftStore);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly view = signal<View>('checking');
  protected readonly errorKey = signal('');
  protected readonly drafts = signal<DraftSummary[]>([]);
  /** Draft being resumed or discarded ('*' = discard all): one action at a time. */
  protected readonly busyId = signal<string | null>(null);
  protected readonly busy = computed(() => this.busyId() !== null);
  protected readonly confirmAll = signal(false);
  protected readonly actionError = signal('');

  constructor() {
    this.load();
  }

  protected load(): void {
    this.view.set('checking');
    this.actionError.set('');
    this.auth
      .me()
      .pipe(
        catchError((err: { status?: number }) => {
          if (err?.status === 401 || err?.status === 403) void this.router.navigateByUrl('/login');
          else this.fail('SSO.ERROR_USER');
          return EMPTY;
        }),
        switchMap(() => {
          if (!this.auth.hasRoles(AUTHENTICATED_ROLES)) {
            void this.router.navigate(['/login'], { queryParams: { error: 'unauthorized' } });
            return EMPTY;
          }
          // After an in-app sign-in (no page reload) the coordinator may still think it is anonymous.
          if (this.session.state() !== 'authenticated') this.session.checkSession();
          return this.api.listDrafts().pipe(
            catchError(() => {
              this.fail('SSO.ERROR_DRAFTS');
              return EMPTY;
            }),
          );
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe(({ drafts }) => {
        if (!drafts?.length) return this.continue();
        this.drafts.set(drafts);
        this.view.set('drafts');
      });
  }

  protected resume(d: DraftSummary): void {
    this.start(d.draft_id);
    this.api
      .getDraft(d.draft_id)
      .pipe(
        switchMap((envelope) =>
          this.api.decryptDraft(envelope).pipe(map(({ payload }) => ({ envelope, payload }))),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe({
        next: ({ envelope, payload }) => {
          const route = getDraftRoute(envelope.draft_type, payload);
          if (!route) return this.stop('SSO.ERROR_NOT_RESUMABLE');
          this.registry.queueRestore(envelope.draft_type, envelope.schema_version, payload);
          clearReturnUrl();
          void this.router.navigateByUrl(route);
        },
        error: (err: { status?: number }) => {
          if (err?.status === 404) this.drop([d.draft_id]);
          this.stop(err?.status === 404 ? 'SSO.ERROR_GONE' : 'SSO.ERROR_RESUME');
        },
      });
  }

  protected discard(d: DraftSummary): void {
    this.start(d.draft_id);
    this.api
      .deleteDraft(d.draft_id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.stop('');
          this.drop([d.draft_id]);
        },
        error: () => this.stop('SSO.ERROR_DISCARD'),
      });
  }

  protected discardAll(): void {
    this.start('*');
    const all = this.drafts();
    forkJoin(
      all.map((d) =>
        this.api.deleteDraft(d.draft_id).pipe(
          map(() => d.draft_id),
          catchError(() => of(null)),
        ),
      ),
    )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((ids) => {
        const deleted = ids.filter((id): id is string => id !== null);
        this.stop(deleted.length < all.length ? 'SSO.ERROR_DISCARD' : '');
        this.drop(deleted);
      });
  }

  protected continue(): void {
    const url = getReturnUrl();
    clearReturnUrl();
    void this.router.navigateByUrl(url);
  }

  protected typeKey(type: string): string {
    return Object.hasOwn(DRAFT_ROUTES, type) ? `SSO.TYPES.${type}` : type;
  }
  protected resumable(type: string): boolean {
    return isResumableType(type);
  }

  /** Removes drafts from the list (and their local copies); an emptied list means nothing to choose. */
  private drop(ids: string[]): void {
    ids.forEach((id) => this.store.delete(id).catch(() => undefined));
    this.drafts.update((list) => list.filter((d) => !ids.includes(d.draft_id)));
    if (!this.drafts().length) this.continue();
  }

  private start(id: string): void {
    this.busyId.set(id);
    this.confirmAll.set(false);
    this.actionError.set('');
  }
  private stop(errorKey: string): void {
    this.busyId.set(null);
    this.actionError.set(errorKey);
  }
  private fail(key: string): void {
    this.errorKey.set(key);
    this.view.set('error');
  }
}
