/* V-ACCOUNT DOM stub installer — LOOK's tests/js/kit/domstub.mjs plus the
 * standard variadic Element.append() it does not implement (my pages use it;
 * it is standard DOM in every browser). Lives in my zone so LOOK's file stays
 * untouched. */
import { installDom as lookInstall, StubNode } from '../kit/domstub.mjs';

let augmented = false;

function augment() {
  if (augmented) return;
  augmented = true;
  if (typeof StubNode.prototype.append !== 'function') {
    StubNode.prototype.append = function append(...kids) {
      for (const c of kids) {
        if (c === null || c === undefined || c === false || c === true) continue;
        if (Array.isArray(c)) { this.append(...c); continue; }
        if (typeof c === 'string') { this.appendChild(document.createTextNode(c)); continue; }
        if (typeof c === 'number') { this.appendChild(document.createTextNode(String(c))); continue; }
        this.appendChild(c);
      }
    };
  }
}

export function installDom() {
  const doc = lookInstall();
  augment();
  return doc;
}
