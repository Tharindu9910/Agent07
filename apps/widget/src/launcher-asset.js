// Inlined so the single-file bundle needs no asset URL on the host page.
const SVG = `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#3c77f7'/><stop offset='1' stop-color='#6d4cf0'/></linearGradient></defs><circle cx='32' cy='32' r='32' fill='url(#g)'/><path d='M18 20h28a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H30l-10 8v-8h-2a4 4 0 0 1-4-4V24a4 4 0 0 1 4-4z' fill='#fff'/><g fill='#4f5ef0'><circle cx='24' cy='31' r='2.6'/><circle cx='32' cy='31' r='2.6'/><circle cx='40' cy='31' r='2.6'/></g></svg>`;

export const LAUNCHER_IMAGE = `data:image/svg+xml,${encodeURIComponent(SVG)}`;
