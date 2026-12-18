import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Api } from '../../../../core/api';
import { SourceReadOptions } from '../../../../core/models';

export type Separator = NonNullable<SourceReadOptions['separator']>;
export type Encoding = NonNullable<SourceReadOptions['encoding']>;

export const SEPARATORS: Separator[] = [',', ';', '\t', '|'];
export const ENCODINGS: Encoding[] = ['utf-8-sig', 'utf-8', 'cp1252', 'latin-1'];

/** hermes_back `SourcePreviewResponse`: what the ingestion will read, as raw text. */
export interface SourcePreview {
  mode: 'csv' | 'xlsx' | 'dset';
  columns: string[];
  rows: (string | null)[][];
  truncated: boolean;
  sheet?: string | null;
  separator?: string | null;
  detected_separator?: string | null;
  declared_separator?: string | null;
  encoding?: string | null;
}

export interface PreviewRequest {
  source_name: string;
  filename: string;
  version?: string;
  separator?: Separator | null;
  encoding?: Encoding | null;
}

/** POST /controls/{id}/preview-source: first lines of an uploaded file, read like the run will read it. */
@Injectable({ providedIn: 'root' })
export class SourcePreviewApi {
  private readonly http = inject(HttpClient);
  private readonly api = inject(Api);

  preview(controlId: string, body: PreviewRequest): Observable<SourcePreview> {
    return this.http.post<SourcePreview>(`${this.api.base}/controls/${encodeURIComponent(controlId)}/preview-source`, body);
  }
}

/** Options to send with the launch: only what differs from what the control declares. */
export function readOptionsFor(preview: SourcePreview | null, chosenEncoding: Encoding | null): SourceReadOptions | null {
  if (!preview || preview.mode !== 'csv') return null;
  const options: SourceReadOptions = {};
  if (preview.separator && preview.separator !== preview.declared_separator) options.separator = preview.separator as Separator;
  if (chosenEncoding) options.encoding = chosenEncoding;
  return Object.keys(options).length ? options : null;
}
