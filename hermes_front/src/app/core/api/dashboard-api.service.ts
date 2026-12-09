import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';
import { toParams } from '../api';

export type DashboardStatus = 'to_judge' | 'late' | 'to_run' | 'in_progress' | 'blocked' | 'done';
export type PrimaryAction = 'judge' | 'run' | 'rerun' | 'close' | 'validate' | 'view';

export interface ControlOwner {
  sub?: string | null;
  name: string;
}

export interface OccRow {
  occurrence_id: number;
  control_id: string;
  name: string;
  version?: string | null;
  frequency: string;
  period_key: string;
  period_label: string;
  status: DashboardStatus | string;
  ko_unjudged: number;
  due_at: string;
  owner: ControlOwner;
  last_run?: { run_id: string; at: string; status: string } | null;
  primary_action: PrimaryAction;
}

export interface ControllerDashboardResponse {
  period: string;
  kpis: { assigned: number; ko_to_judge: number; due_48h: number; runs_30d: number };
  today: OccRow[];
  all: OccRow[];
  this_week: OccRow[];
  anomalies?: {
    occurrence_id?: number | null;
    run_id?: string | null;
    control_id?: string | null;
    by_rule: { rule: string; count: number }[];
  } | null;
}

export interface MilestoneItem {
  id: number;
  period: string;
  label: string;
  due_date: string;
  status: string;
  sort_order: number;
}

export interface ManagerAlert {
  kind: 'ko_unjudged' | 'late' | 'blocked';
  control_id: string;
  owner: ControlOwner;
  message: string;
  action: 'judge' | 'rerun' | 'open';
}

export interface TeamMemberProgress {
  owner: ControlOwner;
  assigned: number;
  done: number;
  ko_to_judge: number;
  late: number;
}

export interface ManagerDashboardResponse {
  period: string;
  kpis: {
    planned: number;
    done: number;
    in_progress: number;
    blocked_or_late: number;
    ko_to_judge: number;
    progress_pct: number;
    to_validate: number;
  };
  progress: { done: number; in_progress: number; blocked: number; todo: number };
  by_frequency: { frequency: string; planned: number; done: number }[];
  milestones: MilestoneItem[];
  alerts: ManagerAlert[];
  team: TeamMemberProgress[];
  rows: OccRow[];
  this_week: OccRow[];
}

@Injectable({ providedIn: 'root' })
export class DashboardApiService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiUrl;

  getController(period: string): Observable<ControllerDashboardResponse> {
    return this.http.get<ControllerDashboardResponse>(`${this.base}/dashboard/controller`, {
      params: toParams({ period }),
    });
  }
  getManager(period: string): Observable<ManagerDashboardResponse> {
    return this.http.get<ManagerDashboardResponse>(`${this.base}/dashboard/manager`, {
      params: toParams({ period }),
    });
  }
  getMilestones(period: string): Observable<MilestoneItem[]> {
    return this.http.get<MilestoneItem[]>(`${this.base}/closing/milestones`, { params: toParams({ period }) });
  }
  updateMilestone(id: number, patch: Partial<MilestoneItem>): Observable<MilestoneItem> {
    return this.http.put<MilestoneItem>(`${this.base}/closing/milestones/${id}`, patch);
  }
}
