// Lighthouse CI: misst Tempo, Barrierefreiheit, gute Praxis und SEO der Startseite.
// Die Grenzwerte sind der Mindeststand; darunter gilt die Prüfung als nicht bestanden.
// Tempo nur als Warnung, weil es auf GitHub-Rechnern schwankt.
const basis = process.env.BASIS_URL || "https://fensterblick.yprwyj2r9t.workers.dev";

module.exports = {
  ci: {
    collect: {
      url: [basis + "/"],
      numberOfRuns: 3, // drei Messungen, Lighthouse nimmt den mittleren Wert
      settings: { chromeFlags: "--no-sandbox", locale: "de" },
    },
    assert: {
      assertions: {
        "categories:performance": ["warn", { minScore: 0.8 }],
        "categories:accessibility": ["error", { minScore: 0.9 }],
        "categories:best-practices": ["error", { minScore: 0.9 }],
        "categories:seo": ["error", { minScore: 0.9 }],
      },
    },
    // Bericht als Datei im Lauf ablegen, nicht bei fremden Diensten hochladen
    upload: { target: "filesystem", outputDir: "./lighthouse-bericht" },
  },
};
