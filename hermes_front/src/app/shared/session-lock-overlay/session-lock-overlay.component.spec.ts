import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { SessionCoordinator } from '../../services/session-coordinator';
import { SessionLockOverlayComponent, formatCountdown } from './session-lock-overlay.component';

describe('SessionLockOverlayComponent', () => {
  it('formats the countdown as mm:ss, rounding up', () => {
    expect(formatCountdown(120_000)).toBe('02:00');
    expect(formatCountdown(61_001)).toBe('01:02');
    expect(formatCountdown(400)).toBe('00:01');
    expect(formatCountdown(-5)).toBe('00:00');
  });

  it('renders nothing when authenticated, a dialog otherwise', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService(),
      ],
    });
    const session = TestBed.inject(SessionCoordinator);
    const fixture = TestBed.createComponent(SessionLockOverlayComponent);
    const el = fixture.nativeElement as HTMLElement;

    session.state.set('authenticated');
    await fixture.whenStable();
    expect(el.querySelector('[role="dialog"]')).toBeNull();

    session.state.set('warning');
    session.remainingMs.set(90_000);
    await fixture.whenStable();
    expect(el.querySelector('[role="dialog"][aria-modal="true"]')).not.toBeNull();
    expect(el.querySelector('[role="timer"]')?.textContent?.trim()).toBe('01:30');

    session.state.set('locked');
    session.draftSaveFailed.set(true);
    await fixture.whenStable();
    expect(el.querySelector('.lock-screen')).not.toBeNull();
    expect(el.querySelector('.panel-warn')).not.toBeNull();
  });
});
