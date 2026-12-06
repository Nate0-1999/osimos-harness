// Select a chat style through the same compact control across Stage and Sheet.
export async function selectConversationStyle(page, style) {
  await page.getByTestId('rack-settings-conversation').press('Enter')
  await page.getByRole('group', { name: 'Chat style' })
    .getByRole('button', { name: style, exact: true }).press('Enter')
}

export async function expectT3Screen(page) {
  await page.frameLocator('iframe[title="T3"]').getByText('T3 fixture surface', { exact: true }).waitFor()
}

export async function expectPhoneConversation(page) {
  await page.locator('.phone-conversation iframe[title="T3"]').waitFor()
  await expectT3Screen(page)
  if (await page.getByTestId('stage-viewport').count() || await page.locator('[data-rack-module]').count()) {
    throw new Error('The phone opened Stage around the conversation')
  }
  const bounds = await page.getByTestId('t3-module-frame').boundingBox()
  const viewport = page.viewportSize()
  if (!bounds || bounds.x !== 0 || bounds.y !== 0 || bounds.width !== viewport.width || bounds.height !== viewport.height) {
    throw new Error(`T3 did not fill the phone viewport: ${JSON.stringify(bounds)}`)
  }
  await page.getByRole('button', { name: 'Out Loud controls' }).waitFor()
}
