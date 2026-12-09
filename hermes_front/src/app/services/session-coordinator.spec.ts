import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { DraftRegistry } from './draft-registry';
import {
  HEARTBEAT_MS,
  IDLE_MS,
  LEADER_KEY,
  LEADER_TIMEOUT_MS,
  SessionCoordinator,
  WARNING_LEAD_MS,
} from './session-coordinator';

const API = '/api/session';

describe('SessionCoordinator', () => {
  let session: SessionCoordinator;
  let http: HttpTestingController;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('BroadcastChannel', undefined); // storage events only: deterministic in tests
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService(),
      ],
    });
    session = TestBed.inject(SessionCoordinator);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    TestBed.resetTestingModule();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  function start(): void {
    session.start();
    http.expectOne(API).flush({
      status: 'active',
      idle_expires_at: new Date(Date.now() + IDLE_MS).toISOString(),
    });
    expect(session.state()).toBe('authenticated');
  }
  const activity = () => session['onActivity']({ isTrusted: true } as Event);
  const toWarning = () => vi.advanceTimersByTimeAsync(IDLE_MS - WARNING_LEAD_MS + 1000);

  describe('state machine', () => {
    it('warns two minutes before the deadline, then locks', async () => {
      start();
      await toWarning();
      expect(session.state()).toBe('warning');
      expect(session.remainingMs()).toBeLessThanOrEqual(WARNING_LEAD_MS);
      await vi.advanceTimersByTimeAsync(WARNING_LEAD_MS);
      expect(session.state()).toBe('locked');
      expect(session.hidesContent()).toBe(true);
      http.expectOne({ method: 'POST', url: `${API}/lock` }).flush({ status: 'locked' });
    });

    it('activity resets the countdown, but not once the warning is shown', async () => {
      start();
      await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
      activity();
      expect(session.remainingMs()).toBe(IDLE_MS);
      await toWarning();
      expect(session.state()).toBe('warning');
      activity();
      expect(session.state()).toBe('warning');
      expect(session.remainingMs()).toBeLessThan(IDLE_MS);
    });

    it('trusts the server idle deadline only within bounds', () => {
      session.start();
      http.expectOne(API).flush({
        status: 'active',
        idle_expires_at: new Date(Date.now() + 10 * 60 * 1000).toISOString(),
      });
      expect(session.remainingMs()).toBe(10 * 60 * 1000);
    });

    it('a 401 on GET /session leaves the user anonymous', () => {
      session.start();
      http.expectOne(API).flush({ status: 'expired' }, { status: 401, statusText: 'Unauthorized' });
      expect(session.state()).toBe('anonymous');
    });

    it('"stay connected" refreshes and returns to authenticated', async () => {
      start();
      await toWarning();
      session.stayConnected();
      http.expectOne({ method: 'POST', url: `${API}/refresh` }).flush({ status: 'active' });
      expect(session.state()).toBe('authenticated');
      expect(session.remainingMs()).toBe(IDLE_MS);
      expect(localStorage.getItem('hermes-session-refreshed')).toContain('"refreshed"');
    });

    it('a 401 on refresh locks the session', async () => {
      start();
      await toWarning();
      session.stayConnected();
      http.expectOne(`${API}/refresh`).flush(null, { status: 401, statusText: 'Unauthorized' });
      await vi.advanceTimersByTimeAsync(0);
      expect(session.state()).toBe('locked');
      http.expectOne(`${API}/lock`).flush({ status: 'locked' });
    });

    it('a 500 on refresh keeps the warning', async () => {
      start();
      await toWarning();
      session.stayConnected();
      http.expectOne(`${API}/refresh`).flush(null, { status: 500, statusText: 'Error' });
      expect(session.state()).toBe('warning');
    });
  });

  describe('drafts', () => {
    function registerDirty(clear = vi.fn()) {
      TestBed.inject(DraftRegistry).register({
        type: 'control-creation',
        schemaVersion: 1,
        label: () => 'New control',
        serialize: () => ({ step: 2 }),
        validate: (p): p is { step: number } => typeof p === 'object',
        restore: () => undefined,
        clear,
        isDirty: () => true,
      });
      return clear;
    }

    it('encrypts dirty drafts before locking and clears them', async () => {
      start();
      const clear = registerDirty();
      session.lock();
      expect(session.state()).toBe('locking');
      expect(clear).toHaveBeenCalled();
      const req = http.expectOne({ method: 'POST', url: `${API}/drafts/encrypt` });
      expect(req.request.body).toEqual({
        draft_type: 'control-creation',
        schema_version: 1,
        label: 'New control',
        payload: { step: 2 },
      });
      req.flush({ draft_id: 'd1', draft_type: 'control-creation', expires_at: '2999-01-01' });
      await vi.advanceTimersByTimeAsync(0);
      expect(session.state()).toBe('locked');
      expect(session.draftSaveFailed()).toBe(false);
      http.expectOne(`${API}/lock`);
    });

    it('flags drafts that could not be saved', async () => {
      start();
      registerDirty();
      session.lock();
      http.expectOne(`${API}/drafts/encrypt`).flush(null, { status: 500, statusText: 'Error' });
      await vi.advanceTimersByTimeAsync(0);
      expect(session.state()).toBe('locked');
      expect(session.draftSaveFailed()).toBe(true);
    });

    it('saves dirty drafts every 60 s, skipping unchanged payloads', async () => {
      start();
      registerDirty();
      await vi.advanceTimersByTimeAsync(60_000);
      http.expectOne(`${API}/drafts/encrypt`).flush({ draft_id: 'd1', expires_at: '2999-01-01' });
      await vi.advanceTimersByTimeAsync(60_000);
      http.expectNone(`${API}/drafts/encrypt`);
    });

    it('clearDraft deletes the server copies of a type', () => {
      session.clearDraft('control-creation');
      http.expectOne({ method: 'DELETE', url: `${API}/drafts/by-type/control-creation` });
    });
  });

  describe('multi-tab', () => {
    const otherTab = (at = Date.now()) =>
      localStorage.setItem(LEADER_KEY, JSON.stringify({ id: 'other-tab', at }));
    const message = (type: string, id: string) =>
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: `hermes-session-${type}`,
          newValue: JSON.stringify({ type, id, from: 'other-tab' }),
        }),
      );

    it('claims leadership when no live leader exists', () => {
      start();
      expect(session.isLeader()).toBe(true);
    });

    it('follows a live leader and takes over after its heartbeat times out', async () => {
      otherTab();
      start();
      expect(session.isLeader()).toBe(false);
      await vi.advanceTimersByTimeAsync(LEADER_TIMEOUT_MS + HEARTBEAT_MS);
      expect(session.isLeader()).toBe(true);
    });

    it('a follower asks the leader to refresh instead of calling the server', async () => {
      otherTab();
      start();
      await toWarning();
      otherTab(); // the leader keeps heart-beating
      session.stayConnected();
      http.expectNone(`${API}/refresh`);
      expect(session.state()).toBe('authenticated'); // optimistic
      expect(localStorage.getItem('hermes-session-refresh-request')).toContain('refresh-request');
    });

    it('the leader serves refresh requests from other tabs', () => {
      start();
      message('refresh-request', 'other-tab:1');
      http.expectOne(`${API}/refresh`).flush({ status: 'active' });
      message('refresh-request', 'other-tab:1'); // same message via the other transport
      http.expectNone(`${API}/refresh`);
    });

    it('a follower locks on a remote lock without calling /session/lock', async () => {
      otherTab();
      start();
      message('lock', 'other-tab:2');
      await vi.advanceTimersByTimeAsync(0);
      expect(session.state()).toBe('locked');
      http.expectNone(`${API}/lock`);
    });
  });
});
