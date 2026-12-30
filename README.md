# Boekestijn en De Wijk op Bluesky

Dit programma kijkt elk uur of er een nieuwe aflevering in de podcastfeed staat en zet die automatisch op Bluesky, met een linkkaart. Bij de allereerste echte run post het niets: het onthoudt dan alleen welke afleveringen er al zijn.

## Instellen (eenmalig)

1. **Maak een app-wachtwoord.** Ga naar <https://bsky.app/settings/app-passwords>, klik op *App-wachtwoord toevoegen*, geef het een naam (bijvoorbeeld `podcast`) en kopieer het wachtwoord. Gebruik nooit je gewone wachtwoord.
2. **Zet de gegevens in GitHub.** Ga naar [Settings → Secrets and variables → Actions](https://github.com/huegrea/BW-Bluesky/settings/secrets/actions) en klik twee keer op *New repository secret*:
   - Name `BSKY_HANDLE`, Secret: de accountnaam zonder @, bijvoorbeeld `naam.bsky.social`
   - Name `BSKY_APP_PASSWORD`, Secret: het app-wachtwoord uit stap 1

## Testen

1. Ga naar [Actions → Nieuwe afleveringen op Bluesky](https://github.com/huegrea/BW-Bluesky/actions/workflows/bluesky.yml).
2. Klik op *Run workflow*, laat het vinkje bij *Proefdraaien* staan en klik op de groene knop.
3. Open de run, klik op *post* en daarna op *Afleveringen controleren en posten*. Je ziet een voorbeeldpost en of het inloggen is gelukt. Er wordt niets gepost.

Daarna gaat alles vanzelf. GitHub start de controle soms wat later dan gepland.

## Stoppen

Ga naar dezelfde pagina onder *Actions*, klik op de drie puntjes rechtsboven en kies *Disable workflow*.

## Voor ontwikkelaars

- `python3 post_afleveringen.py --dry-run` toont een voorbeeldpost, ook zonder inloggegevens.
- `python3 -m unittest discover tests` draait de tests.
- `geposte_afleveringen.json` is het geheugen en wordt door de workflow bijgewerkt. Verwijder je het, dan geldt de volgende run weer als eerste run.
