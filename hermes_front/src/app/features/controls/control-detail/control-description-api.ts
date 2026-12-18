import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../core/api';
import { ControlVersionResponse } from '../../../core/models';

/** Longest description the back accepts (UpdateDescriptionRequest). */
export const DESCRIPTION_MAX = 4000;

/** PUT /controls/{id}/description: each change is a new champion version, like the planning. */
@Injectable({ providedIn: 'root' })
export class ControlDescriptionApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  update(controlId: string, description: string): Observable<ControlVersionResponse> {
    return this.http.put<ControlVersionResponse>(`${this.api.base}/controls/${encodeURIComponent(controlId)}/description`, {
      description,
      make_champion: true,
    });
  }
}
