# Boekestijn en De Wijk op Bluesky

Dit programma kijkt elk uur of er een nieuwe aflevering in de podcastfeed staat en zet de doordeweekse updates automatisch op Bluesky, in deze vorm:

> Ruslands ruimtewapen | Europese zenuwen rond Oekraïne | Iran escaleert
> @ajboekestijn.bsky.social @robdewijk.bsky.social
> www.bnr.nl/podcast/boek...

Daaronder staat een linkkaart naar de aflevering op bnr.nl.

**Wat wordt gepost:** afleveringen van maandag tot en met vrijdag met drie subkopjes. Afleveringen zonder die subkopjes, zoals een ingelaste extra, worden niet gepost. De dagen staan bovenin `post_afleveringen.py` bij `DAGEN`.

**Link:** het programma zoekt de aflevering op bnr.nl. Staat die daar na drie uur nog niet, of laat bnr.nl het programma niet toe, dan gebruikt het de link uit de podcastfeed (omny.fm).

Bij de allereerste echte run post het niets: het onthoudt dan alleen welke afleveringen er al zijn.

## Instellen (eenmalig)

1. **Maak een app-wachtwoord.** Log op Bluesky in als `hugoreitsma.bsky.social`, ga naar <https://bsky.app/settings/app-passwords> en maak een app-wachtwoord aan, bijvoorbeeld met de naam `podcast`. Kopieer het. Gebruik nooit je gewone wachtwoord.
2. **Zet het in GitHub.** Ga naar [Settings → Secrets and variables → Actions](https://github.com/huegrea/BW-Bluesky/settings/secrets/actions), klik op *New repository secret* en vul in:
   - Name: `BSKY_APP_PASSWORD`
   - Secret: het app-wachtwoord uit stap 1

Posten vanaf een ander account kan met een extra secret `BSKY_HANDLE`.

## Testen

1. Ga naar [Actions → Nieuwe afleveringen op Bluesky](https://github.com/huegrea/BW-Bluesky/actions/workflows/bluesky.yml).
2. Klik op *Run workflow*, laat het vinkje bij *Proefdraaien* staan en klik op de groene knop.
3. Open de run, klik op *post* en daarna op *Afleveringen controleren en posten*. Je ziet per aflevering of die gepost zou worden, een voorbeeldpost en of het inloggen is gelukt. Er wordt niets gepost.

Daarna gaat alles vanzelf. GitHub start de controle soms wat later dan gepland.

## Stoppen

Ga naar dezelfde pagina onder *Actions*, klik op de drie puntjes rechtsboven en kies *Disable workflow*.

## Voor ontwikkelaars

- `python3 post_afleveringen.py --dry-run` toont een voorbeeldpost, ook zonder inloggegevens.
- `python3 -m unittest discover tests` draait de tests.
- `geposte_afleveringen.json` is het geheugen en wordt door de workflow bijgewerkt. Verwijder je het, dan geldt de volgende run weer als eerste run.
