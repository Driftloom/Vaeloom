/**
 * Parity guard for the e2e credential environment rule shared with
 * `e2e/api-launcher.py` and `apps/api/scripts/seed.py`: a credential variable
 * uses its documented default only when unset; an explicitly blank value must
 * fail fast instead of authenticating with a published fixture password.
 */

// helpers.ts imports the Playwright test runtime, which cannot load under
// jsdom. Only its credential constants are under test here.
jest.mock('@playwright/test', () => ({ expect: {} }));

const CREDENTIAL_ENV_VARS = [
  'TEST_EMAIL',
  'TEST_PASSWORD',
  'DEMO_EMAIL',
  'DEMO_PASSWORD',
  'OUTSIDER_EMAIL',
  'OUTSIDER_PASSWORD',
  'ONBOARDING_EMAIL',
  'ONBOARDING_PASSWORD',
] as const;

type CredentialEnvVar = (typeof CREDENTIAL_ENV_VARS)[number];

const savedEnv: Partial<Record<CredentialEnvVar, string>> = {};

function loadHelpers(): typeof import('../../../e2e/helpers') {
  jest.resetModules();
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return require('../../../e2e/helpers') as typeof import('../../../e2e/helpers');
}

describe('e2e credential environment rule', () => {
  beforeAll(() => {
    for (const name of CREDENTIAL_ENV_VARS) {
      const value = process.env[name];
      if (value !== undefined) savedEnv[name] = value;
    }
  });

  beforeEach(() => {
    for (const name of CREDENTIAL_ENV_VARS) delete process.env[name];
  });

  afterAll(() => {
    for (const name of CREDENTIAL_ENV_VARS) {
      const value = savedEnv[name];
      if (value === undefined) delete process.env[name];
      else process.env[name] = value;
    }
  });

  it('uses the documented defaults when all variables are unset', () => {
    const helpers = loadHelpers();
    expect(helpers.TEST_USER).toEqual({
      email: 'audit@vaeloom.test',
      password: 'AuditPass123!',
    });
    expect(helpers.SECOND_USER).toEqual({
      email: 'demo@vaeloom.app',
      password: 'demo1234',
    });
    expect(helpers.OUTSIDER_USER).toEqual({
      email: 'outsider@vaeloom.test',
      password: 'OutsiderPass123!',
    });
    expect(helpers.ONBOARDING_USER).toEqual({
      email: 'onboarding@vaeloom.test',
      password: 'OnboardPass123!',
    });
  });

  it('normalizes an overridden email and preserves an overridden password', () => {
    process.env['TEST_EMAIL'] = '  EnvUser@Vaeloom.Test  ';
    process.env['TEST_PASSWORD'] = 'EnvSpecificE2E!42';
    const helpers = loadHelpers();
    expect(helpers.TEST_USER).toEqual({
      email: 'envuser@vaeloom.test',
      password: 'EnvSpecificE2E!42',
    });
  });

  it.each(CREDENTIAL_ENV_VARS)('rejects a blank or whitespace-only %s', (name) => {
    process.env[name] = name.endsWith('_EMAIL') ? '   ' : '';
    expect(() => loadHelpers()).toThrow(`${name} is set but blank`);
  });
});
