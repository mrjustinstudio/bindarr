import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf8');

describe('phones', () => {
  it("don't zoom on a double tap but can still pinch-zoom", () => {
    expect(css).toMatch(/\*\s*\{\s*touch-action:\s*manipulation;/);
    expect(css).not.toMatch(/user-scalable/);
  });

  it("don't zoom into text boxes", () => {
    expect(css).toMatch(/font-size:\s*16px/);
  });
});

describe('on/off switches on phones', () => {
  it('keep their pill shape and a 44 px tap area', () => {
    expect(css).toMatch(/button\[role='switch'\]\s*\{\s*min-height:\s*0;\s*min-width:\s*0;/);
    expect(css).toMatch(/button\[role='switch'\]::before\s*\{[^}]*height:\s*44px;/);
  });
});
