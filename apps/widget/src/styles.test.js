import { describe, expect, it } from 'vitest';
import { splitPropertyRules } from './styles.js';

// Shapes taken from the real Tailwind v4 output in dist/widget.js.
const TW_PROPS = [
  '@property --tw-space-y-reverse{syntax:"*";inherits:false;initial-value:0}',
  '@property --tw-border-style{syntax:"*";inherits:false;initial-value:solid}',
  '@property --tw-gradient-position{syntax:"*";inherits:false}',
  '@property --tw-gradient-from{syntax:"<color>";inherits:false;initial-value:#0000}',
].join('');

describe('splitPropertyRules', () => {
  it('extracts every @property rule', () => {
    const { properties } = splitPropertyRules(TW_PROPS);
    expect(properties.match(/@property/g)).toHaveLength(4);
  });

  it('leaves no @property behind in the scoped sheet', () => {
    const css = `.a{color:red}${TW_PROPS}.b{color:blue}`;
    const { scoped } = splitPropertyRules(css);
    expect(scoped).not.toContain('@property');
  });

  it('preserves the surrounding rules intact', () => {
    const css = `.a{color:red}${TW_PROPS}.b{color:blue}`;
    const { scoped } = splitPropertyRules(css);
    expect(scoped).toBe('.a{color:red}.b{color:blue}');
  });

  it('round-trips: scoped + properties covers the whole sheet', () => {
    const css = `.a{color:red}${TW_PROPS}.b{color:blue}`;
    const { properties, scoped } = splitPropertyRules(css);
    expect(scoped.length + properties.length).toBe(css.length);
  });

  it('does not match greedily across adjacent rules', () => {
    // A greedy `{.*}` would swallow .mid and merge both declarations.
    const css =
      '@property --tw-a{syntax:"*";inherits:false}.mid{color:red}@property --tw-b{syntax:"*";inherits:false}';
    const { properties, scoped } = splitPropertyRules(css);
    expect(scoped).toBe('.mid{color:red}');
    expect(properties.match(/@property/g)).toHaveLength(2);
  });

  it('handles a sheet with no @property rules', () => {
    const { properties, scoped } = splitPropertyRules('.a{color:red}');
    expect(properties).toBe('');
    expect(scoped).toBe('.a{color:red}');
  });

  it('handles an empty sheet', () => {
    expect(splitPropertyRules('')).toEqual({ properties: '', scoped: '' });
  });

  it('tolerates whitespace between the name and block', () => {
    const { properties } = splitPropertyRules(
      '@property   --tw-x   {syntax:"*";inherits:false}'
    );
    expect(properties).toContain('--tw-x');
  });

  it('leaves @layer and @media blocks in the scoped sheet', () => {
    const css = `@layer utilities{.a{color:red}}@media(min-width:40rem){.b{width:1px}}${TW_PROPS}`;
    const { scoped } = splitPropertyRules(css);
    expect(scoped).toContain('@layer utilities');
    expect(scoped).toContain('@media(min-width:40rem)');
    expect(scoped).not.toContain('@property');
  });
});
