import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { Api } from '../../core/api';
import { UserProfileKind, UserProfileRecord } from '../../core/models';
import { ToastService } from '../../core/toast.service';
import { EmptyStateComponent } from '../../shared/empty-state.component';
import { FORMAT_PIPES } from '../../shared/format.pipes';
import { IconComponent } from '../../shared/icon.component';
import { SpinnerComponent } from '../../shared/spinner.component';

type Id = UserProfileRecord['id'];

const GRANT_ERRORS: Record<number, string> = {
  403: 'PROFILES.ERROR_FORBIDDEN',
  409: 'PROFILES.ERROR_DUPLICATE',
  422: 'PROFILES.ERROR_INVALID',
};

/** Admin: grant / revoke the CC&C and DATR business profiles by e-mail. */
@Component({
  selector: 'app-user-profiles-admin',
  imports: [
    ReactiveFormsModule,
    TranslatePipe,
    IconComponent,
    SpinnerComponent,
    EmptyStateComponent,
    ...FORMAT_PIPES,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './user-profiles-admin.component.html',
  styleUrl: './user-profiles-admin.component.scss',
})
export class UserProfilesAdminComponent {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly kinds: UserProfileKind[] = ['ccc', 'datr'];
  protected readonly profiles = signal<UserProfileRecord[]>([]);
  protected readonly loading = signal(true);
  /** A failed load is an error, never an empty list. */
  protected readonly loadError = signal<'forbidden' | 'failed' | null>(null);
  protected readonly saving = signal(false);
  protected readonly grantError = signal('');
  protected readonly confirmId = signal<Id | null>(null);
  protected readonly revokingId = signal<Id | null>(null);

  protected readonly form = new FormGroup({
    email: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.email, Validators.maxLength(320)],
    }),
    profile: new FormControl<UserProfileKind>('ccc', { nonNullable: true }),
  });

  constructor() {
    this.load();
  }

  protected load(): void {
    this.loading.set(true);
    this.loadError.set(null);
    this.api
      .listUserProfiles()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (rows) => {
          this.profiles.set(rows);
          this.loading.set(false);
        },
        error: (err: { status?: number }) => {
          this.loadError.set(err?.status === 403 ? 'forbidden' : 'failed');
          this.loading.set(false);
        },
      });
  }

  protected grant(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { email, profile } = this.form.getRawValue();
    this.saving.set(true);
    this.grantError.set('');
    this.api
      .grantUserProfile(email.trim().toLowerCase(), profile)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (row) => {
          this.saving.set(false);
          this.profiles.update((list) =>
            [...list, row].sort((a, b) => a.email.localeCompare(b.email) || a.profile.localeCompare(b.profile)),
          );
          this.form.reset({ email: '', profile });
          this.toast.show('PROFILES.GRANTED', true);
        },
        error: (err: { status?: number }) => {
          this.saving.set(false);
          this.grantError.set(GRANT_ERRORS[err?.status ?? 0] ?? 'COMMON.SAVE_ERROR');
        },
      });
  }

  protected revoke(row: UserProfileRecord): void {
    this.confirmId.set(null);
    this.revokingId.set(row.id);
    this.api
      .revokeUserProfile(row.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => this.removed(row, 'PROFILES.REVOKED'),
        error: (err: { status?: number }) => {
          // 404: already revoked elsewhere; the row is stale either way.
          if (err?.status === 404) return this.removed(row, 'PROFILES.ALREADY_REVOKED');
          this.revokingId.set(null);
          this.toast.show(err?.status === 403 ? 'PROFILES.ERROR_FORBIDDEN' : 'PROFILES.ERROR_REVOKE');
        },
      });
  }

  private removed(row: UserProfileRecord, message: string): void {
    this.revokingId.set(null);
    this.profiles.update((list) => list.filter((p) => p.id !== row.id));
    this.toast.show(message, true, { email: row.email });
  }
}
