import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ControllerWorkboardComponent } from '../features/dashboard/controller-workboard/controller-workboard.component';
import { ManagerOverviewComponent } from '../features/dashboard/manager-overview/manager-overview.component';
import { ViewModeService } from '../services/view-mode.service';

@Component({
  selector: 'app-home-dashboard',
  imports: [ControllerWorkboardComponent, ManagerOverviewComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (view.mode() === 'manager') {
      <app-manager-overview />
    } @else {
      <app-controller-workboard />
    }`,
})
export class HomeDashboardComponent {
  protected readonly view = inject(ViewModeService);
}
