// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';

/**
 * An element that moves up on hover leaves the pointer resting on its lower
 * edge outside it. Hover ends, it drops back under the pointer, and it flickers
 * for as long as the pointer stays there. Use colour or shadow for hover.
 */
it('no stylesheet moves an element out from under the pointer on hover', () => {
  const src = join(process.cwd(), 'src');
  const offenders = [];
  for (const file of readdirSync(src, { recursive: true })) {
    if (!file.endsWith('.css')) continue;
    const css = readFileSync(join(src, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    for (const [, selector, body] of css.matchAll(/([^{}]*)\{([^{}]*)\}/g)) {
      if (selector.includes(':hover') && /transform:\s*translateY\(-[\d.]+(px|rem)\)/.test(body)) {
        offenders.push(`${file}: ${selector.trim()}`);
      }
    }
  }
  expect(offenders).toEqual([]);
});
