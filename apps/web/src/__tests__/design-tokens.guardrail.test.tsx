/**
 * Memory-area design-token guardrail.
 *
 * Static scan over the Memory + Vault-Sync surfaces. These files shipped with
 * ~447 Tailwind classes referencing `var(--color-*)` custom properties that
 * exist only in `design/tokens/*.json` — never emitted into CSS — plus raw hex
 * colours in the graph palette and `text-white` on light fills. Every one of
 * them rendered as nothing (or wrong), and none of them can fail a rendering
 * test: the CSS is simply absent.
 *
 * Bans, inside `app/workspace/[workspaceId]/memory/**` and `components/memory/**`
 * (test files excluded — honesty tests name phantom strings as negative
 * fixtures):
 *   1. `var(--color-*)` except the allowlisted `--color-focus-ring`, which is
 *      really defined in `globals.css` and really used by keyboard rings.
 *   2. Raw `#RGB` / `#RRGGBB` / `#RRGGBBAA` inside any string literal — the
 *      graph palette lives in const maps and `fill=`/`stroke=` attribute
 *      strings, not only in `className`/`style`.
 *   3. Numeric `rgb(` / `rgba(` — the only legal form is `rgb(var(--token))`.
 *
 * Deliberately RED on the 2026-10-18 tree (fail-before evidence); must be GREEN
 * after Wave 1 of `docs/superpowers/plans/2026-10-18-memory-sync-production-overhaul.md`.
 */

import { readFileSync, readdirSync, statSync } from 'fs';
import { join, resolve } from 'path';

const REPO = resolve(__dirname, '..', '..', '..', '..');
const SRC = join(REPO, 'apps', 'web', 'src');

const SCAN_ROOTS = [
  join(SRC, 'app', 'workspace', '[workspaceId]', 'memory'),
  join(SRC, 'components', 'memory'),
];

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === '__tests__' || entry === 'node_modules') continue;
      walk(full, out);
    } else if (/\.(tsx|ts)$/.test(entry) && !/\.(test|spec)\./.test(entry)) {
      out.push(full);
    }
  }
  return out;
}

const files = SCAN_ROOTS.flatMap((root) => walk(root));
const rel = (f: string) => f.slice(REPO.length + 1).replace(/\\/g, '/');

const read = (f: string) => readFileSync(f, 'utf8');

/** Block comments stripped, `//` line comments stripped unless part of `://`. */
const stripComments = (source: string): string =>
  source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/[^\n]*/g, '$1');

/** `#fff` / `#818cf8` / `#818cf880`; alternation strict so `#1584` is not a hit. */
const HEX_IN_STRING = /(["'`])[^"'`\n]*#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b/g;
const PHANTOM_VAR = /var\(--color-(?!focus-ring)[\w-]*\)/g;
const NUMERIC_RGB = /\brgba?\(\s*\d/g;
const TRANSITION_ALL = /\btransition-all\b/g;
const RAW_PALETTE =
  /\b(?:bg|text|border|ring|from|via|to)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-(?:50|100|200|300|400|500|600|700|800|900|950)\b/g;
const RAW_EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]/gu;

function walkAll(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === '__tests__' || entry === 'node_modules' || entry === '.next') continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walkAll(full, out);
    else if (/\.(tsx|ts)$/.test(entry) && !/\.(test|spec)\./.test(entry)) out.push(full);
  }
  return out;
}

function countMatches(fileList: string[], regex: RegExp, strip = true): number {
  let total = 0;
  for (const f of fileList) {
    const text = strip ? stripComments(read(f)) : read(f);
    total += (text.match(regex) ?? []).length;
  }
  return total;
}

function findOffenders(fileList: string[], regex: RegExp, strip = true): string[] {
  const offenders: string[] = [];
  for (const f of fileList) {
    const text = strip ? stripComments(read(f)) : read(f);
    const hits = text.match(regex);
    if (hits?.length) offenders.push(`${rel(f)} (${hits.length}): ${hits.slice(0, 3).join(', ')}`);
  }
  return offenders;
}

describe('memory-area design tokens', () => {
  it('has files to scan', () => {
    // Guard the guard: an empty scan would make every assertion below vacuous.
    expect(files.length).toBeGreaterThan(15);
  });

  it('uses no phantom var(--color-*) other than the focus-ring allowlist', () => {
    const offenders: string[] = [];
    for (const f of files) {
      for (const m of read(f).matchAll(PHANTOM_VAR)) {
        offenders.push(`${rel(f)}: ${m[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('uses no raw hex colours in string literals (class maps, attrs, styles)', () => {
    const offenders: string[] = [];
    for (const f of files) {
      const text = stripComments(read(f));
      for (const m of text.matchAll(HEX_IN_STRING)) {
        const hex = m[0].slice(m[0].indexOf('#'));
        offenders.push(`${rel(f)}: ${hex}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('uses no numeric rgb()/rgba() (only rgb(var(--token)) is legal)', () => {
    const offenders: string[] = [];
    for (const f of files) {
      for (const m of read(f).matchAll(NUMERIC_RGB)) {
        offenders.push(`${rel(f)}: ${m[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

describe('ui-kit and SP-00 foundation anti-slop floor', () => {
  const uiKitFiles = walkAll(join(REPO, 'packages', 'ui-kit', 'src'));
  const sp00FoundationFiles = [
    join(SRC, 'app', 'error.tsx'),
    join(SRC, 'app', 'loading.tsx'),
    join(SRC, 'app', 'not-found.tsx'),
    join(SRC, 'components', 'shared', 'ConfirmDialog.tsx'),
    join(SRC, 'components', 'shared', 'DataModeBanner.tsx'),
    join(SRC, 'components', 'shared', 'Page.tsx'),
    join(SRC, 'components', 'shared', 'SkipLink.tsx'),
    join(SRC, 'components', 'shared', 'Toast.tsx'),
  ];
  // These 3 files legitimately carry literal theme hex values:
  // global-error.tsx renders without RootLayout CSS; layout.tsx and useTheme.tsx
  // keep <meta name="theme-color"> in sync before and after hydration.
  const sp00ThemeBootstrapFiles = [
    join(SRC, 'app', 'global-error.tsx'),
    join(SRC, 'app', 'layout.tsx'),
    join(SRC, 'hooks', 'useTheme.tsx'),
  ];
  const strictAll = [...uiKitFiles, ...sp00FoundationFiles];
  const nonHexAll = [...strictAll, ...sp00ThemeBootstrapFiles];

  it('has ui-kit and SP-00 files to scan', () => {
    expect(uiKitFiles.length).toBeGreaterThan(50);
    expect(sp00FoundationFiles.length).toBe(8);
  });

  it('keeps ui-kit and SP-00 foundation free of raw hex, phantom vars, and numeric rgb', () => {
    expect(findOffenders(nonHexAll, PHANTOM_VAR, false)).toEqual([]);
    expect(findOffenders(nonHexAll, NUMERIC_RGB, false)).toEqual([]);
    expect(findOffenders(strictAll, HEX_IN_STRING)).toEqual([]);
  });

  it('keeps ui-kit and SP-00 files free of transition-all, raw Tailwind palettes, and raw emoji', () => {
    expect(findOffenders(nonHexAll, TRANSITION_ALL)).toEqual([]);
    expect(findOffenders(nonHexAll, RAW_PALETTE)).toEqual([]);
    expect(findOffenders(nonHexAll, RAW_EMOJI)).toEqual([]);
  });
});

describe('apps/web repo-wide anti-slop ratchet', () => {
  const webFiles = walkAll(SRC);

  /**
   * Monotonic debt ceilings lowered as SP-01..SP-21 clean pages; never raise them.
   * Updated on SP-06 Monochrome Studio + Dashboard pass.
   */
  const CEILINGS = {
    hex: 155,
    transitionAll: 45,
    rawPalette: 355,
    emoji: 59,
  };

  it('scans the full non-test apps/web source tree', () => {
    expect(webFiles.length).toBeGreaterThan(400);
  });

  it('keeps phantom var(--color-*) and numeric rgb()/rgba() at zero repo-wide', () => {
    expect(findOffenders(webFiles, PHANTOM_VAR, false)).toEqual([]);
    expect(findOffenders(webFiles, NUMERIC_RGB, false)).toEqual([]);
  });

  it('prevents regressions in raw hex, transition-all, raw palette classes, and emoji icons', () => {
    const counts = {
      hex: countMatches(webFiles, HEX_IN_STRING),
      transitionAll: countMatches(webFiles, TRANSITION_ALL),
      rawPalette: countMatches(webFiles, RAW_PALETTE),
      emoji: countMatches(webFiles, RAW_EMOJI),
    };

    // eslint-disable-next-line no-console
    console.log(
      `[design-tokens ratchet] hex=${counts.hex}/${CEILINGS.hex} transition-all=${counts.transitionAll}/${CEILINGS.transitionAll} raw-palette=${counts.rawPalette}/${CEILINGS.rawPalette} emoji=${counts.emoji}/${CEILINGS.emoji}`,
    );

    expect(counts.hex).toBeLessThanOrEqual(CEILINGS.hex);
    expect(counts.transitionAll).toBeLessThanOrEqual(CEILINGS.transitionAll);
    expect(counts.rawPalette).toBeLessThanOrEqual(CEILINGS.rawPalette);
    expect(counts.emoji).toBeLessThanOrEqual(CEILINGS.emoji);
  });

  it('prevents contrast-breaking action token pairings under Monochrome Studio', () => {
    const uiKitFiles = walkAll(join(REPO, 'packages', 'ui-kit', 'src'));
    const allFiles = [...webFiles, ...uiKitFiles];
    // Translucent bg-action/NN uses --surface underneath, so --action-fg (dark ink in dark/HC) is unreadable.
    const translucentActionFg =
      /(?<!hover:)bg-action\/\d+\b[^"'`\n]*(?<!hover:)text-action-fg\b|(?<!hover:)text-action-fg\b[^"'`\n]*(?<!hover:)bg-action\/\d+\b/g;
    // Hardcoded black tint with --action-fg breaks contrast on light-ink --action backgrounds.
    const blackTintWithActionFg =
      /\bbg-black\/\d+\b[^"'`\n]*\btext-action-fg\b|\btext-action-fg\b[^"'`\n]*\bbg-black\/\d+\b/g;
    // Hardcoded white text/border on black tint inside active bg-action pill (e.g. ConnectorsHeader regression).
    const connectorsHeader = read(
      join(SRC, 'components', 'capabilities', 'connectors', 'ConnectorsHeader.tsx'),
    );

    expect(findOffenders(allFiles, translucentActionFg)).toEqual([]);
    expect(findOffenders(allFiles, blackTintWithActionFg)).toEqual([]);
    expect(connectorsHeader).not.toMatch(/bg-black\/30\s+text-white|border-white\/20/);
  });

  it('prevents invisible solid bg-error paired with text-error-fg', () => {
    const uiKitFiles = walkAll(join(REPO, 'packages', 'ui-kit', 'src'));
    const allFiles = [...webFiles, ...uiKitFiles];
    // Solid `bg-error` (not translucent `bg-error/NN`) requires `text-error-on-solid`.
    const solidErrorFg =
      /\bbg-error(?![/\w-])[^"'`\n]*\btext-error-fg\b|\btext-error-fg\b[^"'`\n]*\bbg-error(?![/\w-])/g;
    expect(findOffenders(allFiles, solidErrorFg)).toEqual([]);
  });
});
