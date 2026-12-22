/**
 * Spec helper. The DOM of the unit tests has no `showModal()`: this stand-in only marks the dialog open, which is all
 * a spec can see. The top layer, the focus kept inside and Escape are the browser's, and are checked in a browser.
 */
export function stubNativeDialog(): void {
  const proto = HTMLDialogElement.prototype as { showModal?: (this: HTMLDialogElement) => void };
  if (typeof proto.showModal !== 'function') {
    proto.showModal = function (this: HTMLDialogElement): void {
      this.setAttribute('open', '');
    };
  }
}

/**
 * Same for `popover`: the unit-test DOM has neither the methods nor the `:popover-open` selector. The stand-ins keep
 * whether the element is shown and send the `toggle` event the browser sends. Light dismiss, the top layer and the
 * place on the page are the browser's, and are checked in a browser.
 */
export function stubPopover(): void {
  const proto = HTMLElement.prototype as { showPopover?: (this: HTMLElement) => void; hidePopover?: (this: HTMLElement) => void };
  if (typeof proto.showPopover === 'function') return;
  const OPEN = 'data-spec-popover-open';
  const toggle = (el: HTMLElement, newState: 'open' | 'closed') =>
    el.dispatchEvent(Object.assign(new Event('toggle'), { newState, oldState: newState === 'open' ? 'closed' : 'open' }));
  proto.showPopover = function (this: HTMLElement): void {
    this.setAttribute(OPEN, '');
    toggle(this, 'open');
  };
  proto.hidePopover = function (this: HTMLElement): void {
    this.removeAttribute(OPEN);
    toggle(this, 'closed');
  };
  const matches = Element.prototype.matches;
  Element.prototype.matches = function (this: Element, selector: string): boolean {
    return selector === ':popover-open' ? this.hasAttribute(OPEN) : matches.call(this, selector);
  };
}
