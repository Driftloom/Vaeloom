import { expect, test } from '@playwright/test';
import { loginAnywhere, apiRequest, ONBOARDING_USER } from './helpers';

// /onboarding is a protected route, and the wizard is destructive. Both tests
// use the dedicated onboarding principal and reset before asserting, so each
// one starts from PROFILE regardless of what the previous run left behind.
test.describe('onboarding wizard', () => {
  test('loads and renders step indicators for an authenticated account', async ({ page }) => {
    await loginAnywhere(page, ONBOARDING_USER);
    const reset = await apiRequest(page, { method: 'POST', path: '/onboarding/reset' });
    expect(reset.status).toBe(200);
    await page.goto('/onboarding');
    await expect(page.locator('h1')).toContainText(/Set up your workspace/i);
    // Verify wizard step titles are visible
    await expect(page.getByRole('heading', { level: 2, name: 'Profile' })).toBeVisible();
    await expect(page.getByText('Workspace', { exact: true })).toBeVisible();
    await expect(page.getByText('Resume & Skills', { exact: true })).toBeVisible();
    await expect(page.getByText('Integrations', { exact: true })).toBeVisible();
  });

  test('onboarding wizard allows advancing through steps', async ({ page }) => {
    await loginAnywhere(page, ONBOARDING_USER);
    const reset = await apiRequest(page, { method: 'POST', path: '/onboarding/reset' });
    expect(reset.status).toBe(200);
    await page.goto('/onboarding');
    await expect(page.locator('h1')).toContainText(/Set up your workspace/i);

    // Profile Step: fill inputs
    const displayNameInput = page.getByPlaceholder(/Alex Doe/i);
    await expect(displayNameInput).toBeVisible({ timeout: 10000 });
    await displayNameInput.fill('Zero Trust Tester');

    const jobTitleInput = page.getByPlaceholder(/Staff Software Engineer/i);
    await expect(jobTitleInput).toBeVisible();
    await jobTitleInput.fill('Staff Security Architect');

    // Click Continue
    const continueBtn = page.getByRole('button', { name: /continue/i });
    await expect(continueBtn).toBeVisible();
    await continueBtn.click();

    // Verify advancement to WORKSPACE step
    const workspaceInput = page.getByPlaceholder(/Engineering & Career/i);
    await expect(workspaceInput).toBeVisible({ timeout: 10000 });
  });
});
