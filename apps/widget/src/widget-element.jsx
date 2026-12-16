import { render } from 'preact';
import App from './App';
import styles from './index.css?inline';
import { applyWidgetStyles } from './styles.js';

class SupportWidgetElement extends HTMLElement {
  #mount = null;
  #container = null;

  connectedCallback() {
    if (this.#container) return;

    // The widget renders from a container appended to <body>, not from this
    // element's own position in the page. A host ancestor with transform,
    // filter, contain or will-change becomes the containing block for
    // position:fixed descendants, which traps and clips a widget rendered in
    // place. Rendering at body level sidesteps that entirely.
    this.#container = document.createElement('div');
    this.#container.setAttribute('data-support-widget', '');

    // Set inline rather than in CSS: the minifier rewrites large z-index
    // literals to a shorter exponential form and loses precision
    // (2147483000 -> 2147480000), which drops the widget below host banners
    // that sit at the true maximum.
    this.#container.style.zIndex = this.getAttribute('data-z-index') ?? '2147483647';

    document.body.appendChild(this.#container);

    const shadow = this.#container.attachShadow({ mode: 'open' });
    applyWidgetStyles(shadow, styles);

    this.#mount = document.createElement('div');
    shadow.appendChild(this.#mount);

    render(<App />, this.#mount);
  }

  disconnectedCallback() {
    // Without this the component tree, its timers and its socket outlive the
    // element and keep running against a detached DOM.
    if (this.#mount) render(null, this.#mount);
    this.#mount = null;
    this.#container?.remove();
    this.#container = null;
  }
}

if (!customElements.get('support-widget')) {
  customElements.define('support-widget', SupportWidgetElement);
}
