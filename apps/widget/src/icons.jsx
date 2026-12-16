// Inline replacements for the handful of lucide-react icons this widget uses.
// Path data is lucide's, copied verbatim; the dependency is dropped so a
// third-party embed does not carry an icon library it uses five glyphs from.

const base = {
  xmlns: 'http://www.w3.org/2000/svg',
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': 'true',
  focusable: 'false',
};

const icon = (paths) =>
  function Icon({ className = '', ...rest }) {
    return (
      <svg {...base} className={className} {...rest}>
        {paths.map((d) => (
          <path key={d} d={d} />
        ))}
      </svg>
    );
  };

export const X = icon(['M18 6 6 18', 'm6 6 12 12']);

export const File = icon([
  'M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z',
  'M14 2v5a1 1 0 0 0 1 1h5',
]);

export const Minus = icon(['M5 12h14']);

export const Plus = icon(['M5 12h14', 'M12 5v14']);

export const ArrowUp = icon(['m5 12 7-7 7 7', 'M12 19V5']);

export const Bed = icon([
  'M2 4v16',
  'M2 8h18a2 2 0 0 1 2 2v10',
  'M2 17h20',
  'M6 8v9',
]);

export const MapPin = icon([
  'M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0',
  'M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
]);

export const Utensils = icon([
  'M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2',
  'M7 2v20',
  'M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7',
]);

export const Tag = icon([
  'M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z',
  'M8 7.5a.5.5 0 1 1-1 0 .5.5 0 0 1 1 0',
]);

export const Sparkles = icon([
  'M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z',
  'M20 3v4',
  'M22 5h-4',
  'M4 17v2',
  'M5 18H3',
]);

export const Mic = icon([
  'M12 19v3',
  'M19 10v2a7 7 0 0 1-14 0v-2',
  'M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0z',
]);

export const Volume = icon([
  'M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z',
  'M16 9a5 5 0 0 1 0 6',
  'M19.364 18.364a9 9 0 0 0 0-12.728',
]);

export const Stop = icon(['M7 7h10v10H7z']);
