// Tailwind v4 emits `@property --tw-*` registrations for the custom properties
// behind gradients, shadows, backdrop-blur, border-style, font-weight, ring and
// transition-duration. `@property` is document-scoped by spec and is silently
// ignored inside a shadow tree, so injecting the whole sheet into the shadow
// root leaves all of those utilities dead.
//
// The fix: hoist the registrations to document.head once, keep everything else
// scoped to the shadow root.

const PROPERTY_RULE = /@property\s+--[\w-]+\s*\{[^}]*\}/g;

export const PROPS_STYLE_ID = 'sw-tw-props';

/** Separate the document-scoped `@property` rules from the rest of the sheet. */
export function splitPropertyRules(css) {
  const matches = css.match(PROPERTY_RULE) ?? [];
  return {
    properties: matches.join(''),
    scoped: css.replace(PROPERTY_RULE, '').trim(),
  };
}

// Keyed by document so multiple widget instances share one injection, and so a
// fresh document (tests, iframes) starts clean.
const injectedDocuments = new WeakSet();
const sheetCache = new WeakMap();

function injectDocumentProperties(doc, properties) {
  if (!properties || injectedDocuments.has(doc)) return false;
  if (doc.getElementById(PROPS_STYLE_ID)) {
    injectedDocuments.add(doc);
    return false;
  }

  const style = doc.createElement('style');
  style.id = PROPS_STYLE_ID;
  style.textContent = properties;
  doc.head.appendChild(style);
  injectedDocuments.add(doc);
  return true;
}

function sharedSheet(doc, scoped) {
  if (sheetCache.has(doc)) return sheetCache.get(doc);
  try {
    const sheet = new doc.defaultView.CSSStyleSheet();
    sheet.replaceSync(scoped);
    sheetCache.set(doc, sheet);
    return sheet;
  } catch {
    // Constructable stylesheets are unavailable before Safari 16.4.
    sheetCache.set(doc, null);
    return null;
  }
}

/**
 * Apply the widget stylesheet to a shadow root.
 * Returns how the styles were applied, for diagnostics and tests.
 */
export function applyWidgetStyles(shadowRoot, css, doc = shadowRoot.ownerDocument) {
  const { properties, scoped } = splitPropertyRules(css);
  const injectedProperties = injectDocumentProperties(doc, properties);

  const sheet = sharedSheet(doc, scoped);
  if (sheet) {
    shadowRoot.adoptedStyleSheets = [...shadowRoot.adoptedStyleSheets, sheet];
    return { injectedProperties, mode: 'adopted' };
  }

  const style = doc.createElement('style');
  style.textContent = scoped;
  shadowRoot.appendChild(style);
  return { injectedProperties, mode: 'style-element' };
}
