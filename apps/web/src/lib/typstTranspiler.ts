/**
 * Frontend Typst ↔ JSON transpiler — mirrors backend typst_transpiler.py
 * For Overleaf editor: JSON is canonical, Typst is Monaco source.
 * Why edit/see matters: user needs to SEE the markup (Overleaf way) for high-stakes
 * resume control — visual form hides ATS-critical whitespace/tables; source shows it.
 * Live WASM would be 50ms; this fallback is <5ms HTML preview for offline.
 */

function replaceDelimited(
  input: string,
  startToken: string,
  endToken: string,
  format: (inner: string) => string,
): string {
  let out = '';
  let pos = 0;
  while (pos < input.length) {
    const start = input.indexOf(startToken, pos);
    if (start === -1) {
      out += input.slice(pos);
      break;
    }
    const end = input.indexOf(endToken, start + startToken.length);
    if (end === -1) {
      out += input.slice(pos);
      break;
    }
    out += input.slice(pos, start) + format(input.slice(start + startToken.length, end));
    pos = end + endToken.length;
  }
  return out;
}

function replaceCallWithBracket(
  input: string,
  prefix: string,
  format: (inner: string) => string,
): string {
  let out = '';
  let pos = 0;
  while (pos < input.length) {
    const start = input.indexOf(prefix, pos);
    if (start === -1) {
      out += input.slice(pos);
      break;
    }
    const parenClose = input.indexOf(')', start + prefix.length);
    if (parenClose === -1 || input[parenClose + 1] !== '[') {
      out += input.slice(pos, start + prefix.length);
      pos = start + prefix.length;
      continue;
    }
    const bracketClose = input.indexOf(']', parenClose + 2);
    if (bracketClose === -1) {
      out += input.slice(pos);
      break;
    }
    out += input.slice(pos, start) + format(input.slice(parenClose + 2, bracketClose));
    pos = bracketClose + 1;
  }
  return out;
}

function replaceCallOpen(input: string, prefix: string, replacement: string): string {
  let out = '';
  let pos = 0;
  while (pos < input.length) {
    const start = input.indexOf(prefix, pos);
    if (start === -1) {
      out += input.slice(pos);
      break;
    }
    const parenClose = input.indexOf(')', start + prefix.length);
    if (parenClose === -1 || input[parenClose + 1] !== '[') {
      out += input.slice(pos, start + prefix.length);
      pos = start + prefix.length;
      continue;
    }
    out += input.slice(pos, start) + replacement;
    pos = parenClose + 2;
  }
  return out;
}

export function toHtmlPreview(typstSource: string): string {
  // Minimal Typst-like → HTML for instant preview (no server round-trip)
  // Handles: #heading, #text, #list, // provenance, #line, #grid
  // Linear string scans (handles any whitespace incl. NBSP, zero ReDoS).
  let html = typstSource
    .split('\n')
    .map((line) => {
      let idx = line.indexOf('//');
      while (idx !== -1) {
        if (
          line
            .slice(idx + 2)
            .trimStart()
            .startsWith('provenance:')
        ) {
          return line.slice(0, idx);
        }
        idx = line.indexOf('//', idx + 2);
      }
      return line;
    })
    .join('\n');

  // headings
  html = replaceDelimited(
    html,
    '#heading[',
    ']',
    (inner) =>
      `<h2 style="font-size:11pt;text-transform:uppercase;letter-spacing:1.2pt;border-bottom:0.75pt solid #1a1a1a;padding-bottom:2pt;margin:12pt 0 6pt">${inner}</h2>`,
  );
  html = replaceCallWithBracket(
    html,
    '#heading(level: 2',
    (inner) =>
      `<h2 style="font-size:11pt;font-weight:600;border-bottom:0.75pt solid #1a1a1a;margin:10pt 0 6pt">${inner}</h2>`,
  );
  // text bold
  html = replaceDelimited(html, '#text(weight: "bold")[', ']', (inner) => `<b>${inner}</b>`);
  html = replaceCallWithBracket(html, '#text(weight: "bold",', (inner) => `<b>${inner}</b>`);
  // links
  {
    let out = '';
    let pos = 0;
    while (pos < html.length) {
      const start = html.indexOf('#link("', pos);
      if (start === -1) {
        out += html.slice(pos);
        break;
      }
      const quoteEnd = html.indexOf('")[', start + 7);
      const bracketEnd = quoteEnd === -1 ? -1 : html.indexOf(']', quoteEnd + 3);
      if (quoteEnd === -1 || bracketEnd === -1) {
        out += html.slice(pos);
        break;
      }
      const href = html.slice(start + 7, quoteEnd);
      const label = html.slice(quoteEnd + 3, bracketEnd);
      out += html.slice(pos, start) + `<a href="${href}" style="color:#2563eb">${label}</a>`;
      pos = bracketEnd + 1;
    }
    html = out;
  }
  // align/center, line, spacing, layout containers, list
  html = html
    .replaceAll('#align(center)[', '<div style="text-align:center">')
    .replaceAll('#align(left)[', '<div style="text-align:left">');
  html = replaceDelimited(
    html,
    '#line(length: 100%',
    ')',
    () => '<hr style="border:none;border-top:0.75pt solid #1a1a1a;margin:6pt 0"/>',
  );
  html = replaceDelimited(html, '#v(', ')', () => '<div style="height:6pt"></div>');
  html = replaceDelimited(html, '#h(', ')', () => ' ');
  html = replaceDelimited(html, '#page(', ')', () => '');
  html = replaceCallOpen(html, '#rect(', '<div>');
  html = replaceCallOpen(html, '#block(', '<div style="margin-bottom:6pt">');
  html = replaceCallOpen(
    html,
    '#grid(',
    '<div style="display:flex;justify-content:space-between">',
  );
  html = replaceCallOpen(html, '#columns(', '<div>');
  html = replaceCallOpen(html, '#list(marker:', '<ul style="margin-left:14pt;list-style:disc">');
  html = html
    .replaceAll('#list.item[', '<li>')
    .replaceAll(']', '</div>')
    .replaceAll('[', '')
    .split('\n')
    .map((l) => {
      const t = l.trim();
      if (t.startsWith('#set ') || t.startsWith('#let ')) return '';
      if (t.startsWith('- ')) return `<li>${(t.slice(2).split('//')[0] ?? '').trim()}</li>`;
      return l;
    })
    .join('\n');

  // Wrap bullets in ul if needed (linear single-pass).
  if (html.includes('<li>') && !html.includes('<ul')) {
    html = replaceDelimited(
      html,
      '<li>',
      '</li>',
      (inner) => `<ul style="margin-left:14pt"><li>${inner}</li></ul>`,
    );
  }

  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
    @page{size:A4;margin:18mm 20mm} *{margin:0;padding:0;box-sizing:border-box}
    body{font-family:Garamond, Georgia, serif;color:#1a1a1a;font-size:10.5pt;line-height:1.45;padding:16pt}
    h2{font-size:11pt;text-transform:uppercase;letter-spacing:1.2pt;border-bottom:0.75pt solid #1a1a1a;padding-bottom:2pt;margin-bottom:6pt}
    ul{margin-left:14pt} li{margin-bottom:2pt}
  </style></head><body>${html}</body></html>`;
}

export function extractProvenanceMap(source: string): Map<number, string> {
  const map = new Map<number, string>();
  source.split('\n').forEach((line, idx) => {
    const m = line.match(/provenance:\s*([a-zA-Z0-9_\-]+)/);
    if (m && m[1]) map.set(idx + 1, m[1]);
  });
  return map;
}

export function getSelectedText(source: string, startLine: number, endLine: number): string {
  const lines = source.split('\n');
  return lines.slice(Math.max(0, startLine - 1), Math.min(lines.length, endLine)).join('\n');
}
