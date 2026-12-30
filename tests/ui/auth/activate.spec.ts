import { expect, test, type Wire } from '../../harness/fixtures';

test.use({ isolation: 'fresh-hub', userRole: 'admin', hubConfig: { flags: { 'access-keys': true, 'project-access': true } } });

test('return to activation after sign-in and approve a key on a phone', async ({ page, narrowViewport, user, anonymous, idp }) => {
  const headers = { 'Content-Type': 'application/x-www-form-urlencoded' };
  const code = await anonymous.post<Wire.DeviceCode>('/api/auth/device/code', {
    headers, data: new URLSearchParams({ client_id: 'winter-cli', machine_name: 'Build box' }).toString(),
  });
  expect(code.status).toBe(200);
  await idp.profile(user.email);
  await page.setViewportSize(narrowViewport);
  await page.goto('/activate');
  await page.getByTestId('login-provider-stub').click();
  await expect(page).toHaveURL(/\/activate$/);
  await page.getByTestId('device-code').fill(code.body.user_code);
  await page.getByTestId('device-lookup').click();
  await expect(page.getByText('Build box')).toBeVisible();
  await page.getByTestId('device-grant').click();
  await page.getByRole('option', { name: 'Access key', exact: true }).click();
  await page.getByTestId('key-name').fill('nightly');
  await page.getByTestId('key-acts-as').click();
  await page.getByRole('option', { name: 'contributor · Whole tenant', exact: true }).click();
  await page.getByTestId('key-submit').click();
  await expect(page.getByText(/Approved\. Return/)).toBeVisible();
  const result = await anonymous.post<Wire.DeviceKeyToken>('/api/auth/device/token', {
    headers, data: new URLSearchParams({
      client_id: 'winter-cli', device_code: code.body.device_code, grant_type: 'urn:ietf:params:oauth:grant-type:device_code',
    }).toString(),
  });
  expect(result.status).toBe(200);
  expect(result.body.kind).toBe('key');
  expect(result.body.key.name).toBe('nightly');
  const self = await anonymous.get<Wire.PresentedKey>('/api/keys/self', { headers: { Authorization: `Bearer ${result.body.access_token}` } });
  expect(self.body.key.key_id).toBe(result.body.key.key_id);
});
