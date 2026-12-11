import { DestroyRef, Directive, ElementRef, afterNextRender, inject } from '@angular/core';

/**
 * Repeats the horizontal scrollbar of a wide table above it, so the user does not have to reach
 * the bottom of the table to scroll sideways. Put it on the element that scrolls.
 */
@Directive({ selector: '[hermesTopScroll]' })
export class TopScrollDirective {
  constructor() {
    const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    const destroyRef = inject(DestroyRef);

    afterNextRender(() => {
      const bar = document.createElement('div');
      const spacer = document.createElement('div');
      // Decorative duplicate: keyboard and screen-reader users scroll the table itself.
      bar.setAttribute('aria-hidden', 'true');
      bar.style.cssText = 'overflow-x:auto;overflow-y:hidden;';
      spacer.style.height = '1px';
      bar.append(spacer);
      host.before(bar);

      const follow = (from: HTMLElement, to: HTMLElement) => () => {
        if (to.scrollLeft !== from.scrollLeft) to.scrollLeft = from.scrollLeft;
      };
      const onBar = follow(bar, host);
      const onHost = follow(host, bar);
      bar.addEventListener('scroll', onBar, { passive: true });
      host.addEventListener('scroll', onHost, { passive: true });

      const measure = () => {
        const overflows = host.scrollWidth > host.clientWidth;
        bar.style.display = overflows ? '' : 'none';
        // Same scroll range as the host, even when the host also has a vertical scrollbar.
        spacer.style.width = `${host.scrollWidth + bar.clientWidth - host.clientWidth}px`;
      };
      const observer = new ResizeObserver(measure);
      observer.observe(host);
      if (host.firstElementChild) observer.observe(host.firstElementChild);

      destroyRef.onDestroy(() => {
        observer.disconnect();
        host.removeEventListener('scroll', onHost);
        bar.remove();
      });
    });
  }
}
