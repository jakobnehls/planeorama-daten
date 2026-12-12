// Einstellungen für die Playwright-Tests.
// BASIS_URL bestimmt, welche Seite geprüft wird (Standard: die Live-Seite).
// Für eine Vorschau vor dem Live-Schalten: BASIS_URL=https://<vorschau-adresse> npx playwright test
const { defineConfig, devices } = require("@playwright/test");

module.exports = defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 20_000 },
  retries: 1, // ein zweiter Versuch, damit ein kurzer Netz-Wackler nicht gleich Alarm schlägt
  workers: 1, // nacheinander, um die Seite (und das Flugplan-Kontingent) zu schonen
  reporter: [["list"], ["html", { open: "never", outputFolder: "bericht" }]],
  use: {
    baseURL: process.env.BASIS_URL || "https://fensterblick.yprwyj2r9t.workers.dev",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
    locale: "de-DE",
    timezoneId: "Europe/Berlin",
  },
  projects: [
    { name: "Desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "Handy", use: { ...devices["Pixel 7"] } },
  ],
});
