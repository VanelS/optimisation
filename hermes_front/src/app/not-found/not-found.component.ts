import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { EmptyStateComponent } from '../shared/empty-state.component';

@Component({
  selector: 'app-not-found',
  imports: [EmptyStateComponent, RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<section class="card page">
    <h1 class="sr-only">{{ 'NOT_FOUND.TITLE' | translate }}</h1>
    <hermes-empty-state icon="help" title="NOT_FOUND.TITLE" message="NOT_FOUND.MESSAGE">
      <div class="row">
        <a class="btn btn-primary" routerLink="/">{{ 'NAV.DASHBOARD' | translate }}</a>
        <a class="btn" routerLink="/controls">{{ 'NAV.CATALOG' | translate }}</a>
      </div>
    </hermes-empty-state>
  </section>`,
})
export class NotFoundComponent {}
