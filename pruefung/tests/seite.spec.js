// Prüfungen der PlaneOrama-Seite in einem echten Browser.
// Jeder Test sammelt Fehler aus der Browser-Konsole; ein einziger Fehler lässt den Test durchfallen.
const { test, expect } = require("@playwright/test");

// Kurzstrecke Frankfurt–Nizza. Solange sie als Beta-Beispiel eingebaut ist, kostet sie kein Flugplan-Kontingent;
// fällt das Beispiel weg, läuft dieselbe Flugnummer über den echten Flugplan (dann 1 Abfrage pro Tag).
const KURZ = "LH1022";
// Echte Flugnummern über den Flugplan-Dienst. Jede kostet höchstens eine Abfrage pro Tag,
// weil der Server das Ergebnis zwischenspeichert.
const EXTERN = ["LH400", "LH500"];

function morgen() {
  const d = new Date(Date.now() + 86400000);
  return d.toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" }); // Format JJJJ-MM-TT
}

// Konsole und Seitenfehler mitschreiben
function fehlerSammeln(page) {
  const fehler = [];
  page.on("console", (m) => { if (m.type() === "error") fehler.push("Konsole: " + m.text()); });
  page.on("pageerror", (e) => fehler.push("Skriptfehler: " + e.message));
  page.on("response", (r) => { if (r.status() >= 500) fehler.push(`Server ${r.status()}: ${r.url()}`); });
  return fehler;
}

async function suchen(page, code, datum) {
  await page.locator("#fn").fill(code);
  if (datum) await page.locator("#date").fill(datum);
  await page.locator("#fn").press("Enter");
}

async function ergebnisPruefen(page) {
  const out = page.locator("#out");
  await expect(page.locator("#err")).toHaveText("");
  await expect(out).not.toBeEmpty();
  // Karte: MapLibre zeichnet in ein <canvas>; ohne WebGL gibt es eine einfache SVG-Karte
  const karte = page.locator("#karte");
  await expect(karte).toBeVisible();
  await expect(karte.locator("canvas.maplibregl-canvas, svg").first()).toBeVisible();
  const box = await karte.boundingBox();
  expect(box && box.width > 100 && box.height > 100, "Karte ist zu klein oder fehlt").toBeTruthy();
}

test.describe("Startseite", () => {
  test("lädt ohne Fehler und zeigt die Suche", async ({ page }) => {
    const fehler = fehlerSammeln(page);
    const antwort = await page.goto("/");
    expect(antwort.status()).toBe(200);
    await expect(page).toHaveTitle(/PlaneOrama/);
    await expect(page.locator("#fn")).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(fehler).toEqual([]);
  });

  test("Datenschutz und Impressum sind erreichbar", async ({ request }) => {
    for (const pfad of ["/datenschutz.html", "/impressum.html"]) {
      const r = await request.get(pfad);
      expect(r.status(), pfad).toBe(200);
    }
  });

  test("Server-Daten sind nicht öffentlich abrufbar", async ({ request }) => {
    for (const pfad of ["/data/fluege.json", "/data/bahn_modell.json", "/src/worker.js"]) {
      const r = await request.get(pfad);
      const text = await r.text();
      expect(r.status() === 404 || !text.includes("quellen"), `${pfad} darf nicht ausgeliefert werden`).toBeTruthy();
    }
  });
});

test.describe("Flugsuche im Browser", () => {
  test(`Kurzstrecke ${KURZ}: Ergebnis und Karte`, async ({ page }) => {
    const fehler = fehlerSammeln(page);
    await page.goto("/");
    await suchen(page, KURZ, morgen());
    await ergebnisPruefen(page);
    expect(fehler).toEqual([]);
  });

  test(`Langstrecke ${EXTERN[0]} (echter Flugplan): Ergebnis und Karte`, async ({ page }) => {
    const fehler = fehlerSammeln(page);
    await page.goto("/");
    await suchen(page, EXTERN[0], morgen());
    await ergebnisPruefen(page);
    expect(fehler).toEqual([]);
  });

  // Fehler vom 24.12.2026: Die Suche war erst nach der Antwort von /api/flights bereit; wer vorher abschickte,
  // bekam die Seite neu geladen statt eines Ergebnisses. Hier wird /api/flights künstlich um 1,5 s verzögert
  // und sofort gesucht – das Ergebnis muss trotzdem erscheinen, ohne dass die Seite neu lädt.
  test(`Suche sofort nach dem Laden (/api/flights 1,5 s verzögert): ${KURZ}`, async ({ page }) => {
    const fehler = fehlerSammeln(page);
    let verzoegert = 0;
    await page.route("**/api/flights*", async (route) => {
      verzoegert++;
      await new Promise((r) => setTimeout(r, 1_500));
      await route.continue().catch(() => {}); // Seite evtl. schon weiter – dann nichts mehr zu tun
    });
    await page.goto("/");
    let neuGeladen = 0;
    page.on("domcontentloaded", () => neuGeladen++); // nur echtes Neuladen, keine Adressänderung per history
    await suchen(page, KURZ, morgen());
    await ergebnisPruefen(page);
    expect(neuGeladen, "Die Seite hat sich beim Abschicken neu geladen").toBe(0);
    if (verzoegert === 0) test.info().annotations.push({ type: "Hinweis", description: "/api/flights wurde nicht abgefragt – Verzögerung hat nicht gegriffen" });
    expect(fehler).toEqual([]);
  });

  test("alle Beispiel-Knöpfe liefern ein Ergebnis", async ({ page }, info) => {
    test.skip(info.project.name !== "Desktop", "reicht einmal");
    const fehler = fehlerSammeln(page);
    await page.goto("/");
    // Die Knöpfe entstehen erst, wenn /api/flights geantwortet hat → bis zu 5 s auf den ersten warten
    await page.locator("#samples [data-c]").first().waitFor({ state: "attached", timeout: 5_000 }).catch(() => {});
    const anzahl = await page.locator("#samples [data-c]").count();
    test.skip(anzahl === 0, "auch nach 5 s keine Beispiel-Knöpfe auf der Seite");
    for (let i = 0; i < anzahl; i++) {
      // Am PC verschwinden die Beispiele, sobald ein Flug offen ist (30.12.2026): für jedes Beispiel neu von der Startseite aus
      if (i > 0) { await page.goto("/"); await page.locator("#samples [data-c]").first().waitFor({ state: "attached", timeout: 5_000 }); }
      const knopf = page.locator("#samples [data-c]").nth(i);
      const code = await knopf.getAttribute("data-c");
      await knopf.click();
      // warten, bis die Bordkarte den neuen Flug zeigt (sonst prüft der Test noch den vorigen)
      await expect(page.locator("#out")).toContainText(code.replace(/^([A-Z0-9]{2})/, "$1 "));
      // Flüge mit mehreren Abschnitten zeigen erst eine Auswahl
      const abschnitt = page.locator("#out [data-leg]").first();
      if (await abschnitt.isVisible().catch(() => false) && !(await page.locator("#karte").count())) await abschnitt.click();
      await test.step(code, () => ergebnisPruefen(page));
    }
    expect(fehler).toEqual([]);
  });
});

test.describe("Schnittstelle /api", () => {
  test.beforeEach(({}, info) => test.skip(info.project.name !== "Desktop", "Schnittstelle nur einmal prüfen"));

  test("/api/flights antwortet (Beispielflüge dürfen auch fehlen)", async ({ request }) => {
    const r = await request.get("/api/flights");
    expect(r.status()).toBe(200);
    const liste = await r.json();
    expect(Array.isArray(liste)).toBeTruthy();
    for (const f of liste) expect(f).toMatchObject({ code: expect.any(String), von: expect.any(String), nach: expect.any(String) });
  });

  test(`/api/flight ${KURZ} liefert Flug, Flughäfen und Highlights`, async ({ request }) => {
    const r = await request.get(`/api/flight?code=${KURZ}&date=${morgen()}`);
    expect(r.status()).toBe(200);
    const d = await r.json();
    expect(d.flug).toBeTruthy();
    expect(Object.keys(d.flughaefen || {}).length).toBeGreaterThanOrEqual(2);
    expect(Array.isArray(d.sehenswuerdigkeiten)).toBeTruthy();
  });

  for (const code of EXTERN) {
    test(`/api/flight ${code}: Route, Varianten und Richtungs-Sicherheit gültig`, async ({ request }) => {
      const r = await request.get(`/api/flight?code=${code}&date=${morgen()}`);
      expect(r.status(), `Antwort: ${await r.text().catch(() => "")}`.slice(0, 300)).toBe(200);
      const d = await r.json();
      const f = d.flug;
      expect(f, "Feld flug fehlt").toBeTruthy();
      expect(Array.isArray(f.korridor)).toBeTruthy();
      expect(f.routen_sicherheit).toBeGreaterThan(0);
      expect(f.routen_sicherheit).toBeLessThanOrEqual(1);
      // varianten_p fehlt zu Recht, wenn das Richtungs-Modell nicht greift (z. B. kein Wind im Vorrat).
      // Wenn es da ist, muss es stimmen.
      if (f.varianten_p == null) {
        test.info().annotations.push({ type: "Hinweis", description: `${code}: keine varianten_p (Modell greift nicht, evtl. Wettervorrat leer)` });
      } else {
        expect(Array.isArray(f.varianten)).toBeTruthy();
        const p = f.varianten_p;
        expect(p.length).toBe(f.varianten.length);
        for (const x of p) { expect(x).toBeGreaterThanOrEqual(0); expect(x).toBeLessThanOrEqual(1); }
        const summe = p.reduce((a, b) => a + b, 0);
        expect(Math.abs(summe - 1), `Summe der Wahrscheinlichkeiten ist ${summe}`).toBeLessThan(0.02);
        expect(f.richtung_sicherheit, "richtung_sicherheit fehlt").toBeTruthy();
        for (const k of ["start", "landung"]) {
          const v = f.richtung_sicherheit[k];
          if (v !== null) { expect(v).toBeGreaterThan(0); expect(v).toBeLessThanOrEqual(1); }
        }
      }
    });
  }
});
