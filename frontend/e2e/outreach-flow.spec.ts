import { expect, test } from '@playwright/test'

test('aday keşfi, kısa liste, otomatik e-posta bulma ve onaya hazır taslak', async ({ page, request }) => {
  test.setTimeout(180_000)
  const campaignName = `E2E Summit ${Date.now()}`

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Genel Bakış' })).toBeVisible()
  await page.getByRole('link', { name: 'Kampanyalar' }).click()
  await page.getByRole('button', { name: 'Yeni kampanya' }).click()
  await page.getByLabel('Summit adı').fill(campaignName)
  await page.getByLabel('Açıklama').fill('Tarayıcı uçtan uca kabul kampanyası')
  await page.getByLabel('Hedef alanlar').fill('')
  await page.getByLabel('Hedef unvanlar').fill('')
  await page.getByLabel('Kıdem seviyeleri').fill('')
  await page.getByLabel('Hedef lokasyonlar').fill('Turkey')
  await page.getByRole('button', { name: 'Kaydet' }).click()

  await expect(page.getByRole('heading', { name: campaignName })).toBeVisible()
  const campaignCard = page.locator('.MuiCard-root').filter({ hasText: campaignName }).first()
  await campaignCard.getByRole('button', { name: 'Aday keşfet' }).click()

  await page.getByRole('link', { name: 'Konuşmacılar' }).click()
  await expect(page.locator('tbody tr').first()).toBeVisible({ timeout: 40_000 })
  const candidatesResponse = await request.get('/api/candidates')
  expect(candidatesResponse.ok()).toBeTruthy()
  const candidates = await candidatesResponse.json()
  const candidate = candidates.find((item: { workflow_status: string }) => item.workflow_status === 'YENİ')
  expect(candidate).toBeTruthy()
  const candidateName = `${candidate.first_name} ${candidate.last_name}`.trim()
  const firstRow = page.locator('tbody tr').filter({ hasText: candidateName }).first()
  await expect(firstRow.getByText(candidateName, { exact: true })).toBeVisible()

  await firstRow.getByText('Seç', { exact: true }).click()
  // Kısa listeye almak e-posta bulucuyu ve ilk davet taslağını otomatik başlatır.
  await expect.poll(async () => {
    const response = await request.get(`/api/communications?candidate_id=${candidate.candidate_id}`)
    const messages = await response.json()
    return messages[0]?.approval_status
  }, { timeout: 60_000 }).toBe('ONAY BEKLİYOR')
  const messages = await (await request.get(`/api/communications?candidate_id=${candidate.candidate_id}`)).json()
  expect(messages).toHaveLength(1)
  expect(messages[0].channel).toBe('E-POSTA')

  await page.getByRole('link', { name: 'Onay Kuyruğu' }).click()
  const approvalCard = page.locator('.MuiCard-root').filter({ hasText: candidateName }).first()
  // Onaylamak gerçek e-posta gönderir; kabul testi gönderimden önce durur.
  await expect(approvalCard.getByRole('button', { name: 'Onayla' })).toBeVisible({ timeout: 40_000 })
  await expect(page.getByRole('link', { name: 'LinkedIn Yardımcısı' })).toHaveCount(0)
})
