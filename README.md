# Hlídač pracovních nabídek

Třikrát denně (6:17, 12:17, 18:17) projde Jobs.cz, Prace.cz, StartupJobs.cz a otevřená data
Úřadu práce (MPSV), vybere nabídky v Praze podle `kriteria.yml` a zapíše je do `docs/nabidky.json`.
Přehled je na GitHub Pages (složka `docs`).

- **Změna kritérií:** uprav `kriteria.yml` (dotazy pro vyhledávání, vzory názvů pozic, lokalita). Po uložení se hlídač spustí sám.
- **Ruční spuštění:** záložka Actions → Hlídač pracovních nabídek → Run workflow.
- Nabídky, které zmizí ze zdroje, se označí jako stažené a po 60 dnech se smažou.
- Když některý zdroj selže, ostatní běží dál; stav zdrojů je v patičce stránky.
