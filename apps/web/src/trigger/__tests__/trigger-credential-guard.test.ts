/**
 * A structural guard, not a behaviour test.
 *
 * The duplication this file prevents is the dangerous kind: three tasks that
 * each hand-roll their own fetch, where one of them has a credential and the
 * other two do not. Copy-paste drift between siblings is invisible to every
 * per-task suite — each one only ever asserts its own behaviour.
 *
 * So this test reads the task sources themselves and asserts the invariant:
 * every task that talks to the Vaeloom backend goes through the one shared
 * call path (`./service-call`), which is where the credential is attached.
 */
import fs from 'node:fs';
import path from 'node:path';

const TRIGGER_DIR = path.join(__dirname, '..');

/**
 * `example.ts` is the Trigger starter template. It makes no backend call at all,
 * so it has no credential to send and is excluded deliberately.
 */
const NON_CALLING_TASKS = new Set(['example.ts']);

/**
 * The shared call path itself. It is not a task — it is the implementation the
 * tasks call — so it is exempt from the "must go through `callBackend`" rule
 * below (it cannot call itself) and is checked separately at the bottom of this
 * file instead.
 */
const SHARED_HELPER = 'service-call.ts';

/** Every Trigger task that is expected to reach the backend. */
const taskFiles = fs
  .readdirSync(TRIGGER_DIR)
  .filter((name) => name.endsWith('.ts') && !name.startsWith('__'))
  .filter((name) => !NON_CALLING_TASKS.has(name))
  .filter((name) => name !== SHARED_HELPER);

describe('every Trigger task that calls the backend goes through service-call', () => {
  it('finds the task files to check', () => {
    // If this ever drops to zero the guard would pass vacuously.
    expect(taskFiles.length).toBeGreaterThan(0);
    expect(taskFiles).toEqual(expect.arrayContaining(['document-ingest.ts']));
  });

  it('the shared helper exists', () => {
    expect(fs.existsSync(path.join(TRIGGER_DIR, SHARED_HELPER))).toBe(true);
  });

  it.each(taskFiles)('%s builds its request through the shared helper', (name) => {
    const source = fs.readFileSync(path.join(TRIGGER_DIR, name), 'utf8');

    expect(source).toMatch(/from '\.\/service-call'/);
    expect(source).toMatch(/callBackend\(/);
  });

  it.each(taskFiles)('%s never hand-rolls an X-API-Key header', (name) => {
    const source = fs.readFileSync(path.join(TRIGGER_DIR, name), 'utf8');

    // The credential belongs to the shared helper. A second literal header here
    // would be a second implementation that could drift from the first.
    expect(source).not.toMatch(/['"]X-API-Key['"]\s*:/);
  });
});

describe('the shared helper is the only place that knows the credential', () => {
  it('service-call.ts resolves the key and attaches the header', () => {
    const source = fs.readFileSync(path.join(TRIGGER_DIR, SHARED_HELPER), 'utf8');

    expect(source).toMatch(/VAELOOM_SERVICE_API_KEY/);
    expect(source).toMatch(/['"]X-API-Key['"]\s*:/);
  });

  it('no task file resolves the credential on its own', () => {
    // The key must not be resolved outside the helper either: a second resolver
    // is a second place to get the shape gate wrong.
    for (const name of taskFiles) {
      const source = fs.readFileSync(path.join(TRIGGER_DIR, name), 'utf8');

      expect(source).not.toMatch(/VAELOOM_SERVICE_API_KEY/);
      expect(source).not.toMatch(/BACKEND_API_KEY/);
    }
  });
});
