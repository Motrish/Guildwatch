# Phase 2 – Sicherheits- und Staging-Abnahmestand

Stand: 20.12.2026. **Technische Integration bestanden; funktionale Betreiberabnahme 78/78 gemeldet; vollständige isolierte Sicherheitsabnahme nicht abgeschlossen. Keine Aktivierungs- oder Releasefreigabe.**

Dieses Protokoll ergänzt den [zentralen P0-Abnahmeplan](P0_STAGING_ACCEPTANCE.md), dessen Kriterien unverändert gelten. Es unterscheidet GitHub-verifizierte Nachweise, Betreiberberichte und ausstehende Nachweise. Keine produktiven Daten, Secrets oder personenbezogenen Testartefakte werden dokumentiert.

## Technische Nachweise

- [PR #245](https://github.com/Motrish/Guildwatch/pull/245), Merge [89b89a7a](https://github.com/Motrish/Guildwatch/commit/89b89a7a7875f37d3c0e5473c9940dd2d966fcb3), [Main-Push-CI #1290](https://github.com/Motrish/Guildwatch/actions/runs/50614825540): fünf erforderliche Jobs erfolgreich, 481 PostgreSQL-Tests sowie Chromium, Compose und Benchmark; [Asset-Audit #23](https://github.com/Motrish/Guildwatch/actions/runs/50614825518) erfolgreich.
- Zum Dokumentationsstand: [main 8d339bb8](https://github.com/Motrish/Guildwatch/commit/8d339bb895a8ce97572ac7db616e21408d0f9a62), [Push-CI #1310](https://github.com/Motrish/Guildwatch/actions/runs/50673785188) erfolgreich. Kein Nachweis, dass dieser SHA auf Staging läuft.
- #102 abgeschlossen: aktives BranchProtect-Ruleset, keine Bypässe, fünf Pflichtjobs; dokumentierter negativer Enforcement-Test #243. Keine Änderungen an Schutzregeln.
- [CodeQL](https://github.com/Motrish/Guildwatch/security/code-scanning): #2, #3, #7 automatisch geschlossen; noch ein offener High-Alert #6 (bnet_auth.py). Kontextprüfung dokumentiert in [#85](https://github.com/Motrish/Guildwatch/issues/85#issuecomment-7894214277); kein Dismissal und keine vollständige Entwarnung. Der SHA-256-Pfad betrifft u.a. zufällige OAuth-/Recovery-Bindungen und Konfigurationsfingerprints, nicht nachgewiesene Passwortauthentifizierung. Disposition bleibt offen.
- [Secret Scanning](https://github.com/Motrish/Guildwatch/security/secret-scanning): keine offenen/geschlossenen Alerts im geprüften Inventar. [Dependabot-Alerts](https://github.com/Motrish/Guildwatch/security/dependabot) deaktiviert; grüner dependency-audit ist kein Ersatz für laufende Alertüberwachung. Security Policy und private Vulnerability Reporting deaktiviert laut Owner-Inventar. Keine Einstellungen verändert.

## Funktionale Betreiberberichte

Alle folgenden Ergebnisse sind vom Betreiber als bestanden gemeldet, nicht unabhängig reproduziert oder per Laufzeit-SHA attestiert. Erfolgreicher Login über den HTTPS-Testhost, dedizierter Discord-Testbot/Server, Kontoverknüpfung, private Slash-Antwort und Raid-Veröffentlichung wurden zusätzlich gemeldet; diese Grundfunktionen sind nicht in den 78 Einzelkriterien enthalten.

| Bereich | Gemeldet | Bericht und Inhalt |
|---|---:|---|
| Discord #42 / #37 / #179 | 9/9 | [Bericht](https://github.com/Motrish/Guildwatch/issues/42#issuecomment-7888801670): Web-Anmeldung/Rollen-/Statuswechsel, Discord unsicher/verspätet/Notiz/Abmeldung/Zurückziehen, keine Duplikate. Fehlende Teilnehmernamen später als sichtbar gemeldet; keine unabhängige Ursachen- oder Fixattestation. |
| Rangmatrix #179 | 8/8 | [Bericht](https://github.com/Motrish/Guildwatch/issues/179#issuecomment-7889011559): Anzeige, 0/R/W, deaktiviertes Speichern, reine Migrationsvorschau, gesperrte Rollback-Vorschau bzw. Bestätigung, bestehende Rechte. |
| Module #106 | 10/10 | [Bericht](https://github.com/Motrish/Guildwatch/issues/106#issuecomment-7889100631): Terminantworten Web/Discord gesperrt, neue Veröffentlichungen unterbunden, Loot-Direktzugriff verweigert, Menüs/BiS ausgeblendet, Wiederaktivierung bestehender erlaubter Module mit Datenerhalt. |
| Schlüssel/Zugänge #79 | 12/12 | [Bericht](https://github.com/Motrish/Guildwatch/issues/79#issuecomment-7889242846): Einladung erstellen/einlösen/schließen/widerrufen ohne Rechteerhöhung, unabhängige Mitgliedschaft erhalten, ICS erstellen/erneuern/widerrufen. |
| Mitgliedschaft #35 | 10/10 | [Bericht](https://github.com/Motrish/Guildwatch/issues/35#issuecomment-7889273345): echter Eintritt/Austritt, Main-Auswahl und private Daten/Rechte, manueller und automatischer Roster-Refresh. |
| Rollen #37 | 15/15 | [Bericht](https://github.com/Motrish/Guildwatch/issues/37#issuecomment-7890189405): Mitglied, Offizierslabel, Raidlead, Gildenleiter, Admin, Rangwechsel, getrennte manuelle Rechte, Entzug, Audit und private Zugänge. |
| Datenschutz #105 | 14/14 | [Bericht](https://github.com/Motrish/Guildwatch/issues/105#issuecomment-7894189359): eigener Export inkl. Charakter/Raidnotiz/Discord/Kalender, keine Fremddaten/Secrets, ICS-Widerruf, Discord-Entkopplung/Wiederverknüpfung, Admin-Selbstlöschung gesperrt. |
| **Summe** | **78/78** | **Keine weiterhin reproduzierbaren Funktionsfehler aus diesen Berichten. Kein Beleg für vollständige Security-Abnahme.** |

## Tatsächliche Betreiberblocker und fehlende Nachweise

| Blocker | Beobachtung / fehlender Nachweis | Abschlussbedingung |
|---|---|---|
| Isolation (#85, alle stateful P0-Tests) | Separater unprivilegierter LXC ohne Produktionsmounts berichtet; dedizierte Hostnetzfilter auf Betreiberwunsch entfernt, Host-Hardening übersprungen. Gemeinsames LAN, IPv6 zuvor vorhanden. Kein Nachweis vollständiger Isolation oder sicherer Proxygrenze. | Isolierte Testumgebung gemäß Abnahmeplan oder dokumentierter, gleichwertiger Nachweis. Keine eigenmächtige erneute Hoständerung; bisherige Funktionsberichte bleiben gültig als Betreiberberichte. |
| Laufzeitidentität und Proxy (#85) | HTTPS-Login erfolgreich gemeldet; zuletzt App-Port auf Host direkt publiziert. SHA, VERSION, aktueller Dienstzustand, Health, Header und tatsächliche Backend-/Proxy-Bindung nicht als abschließende Shell-Ausgabe vorgelegt. | Sanitierte Laufzeitausgabe und Kontrolle der tatsächlichen vertrauenswürdigen Proxy-/Backend-Grenze. Version allein reicht nicht. Keine Secrets aus .env oder Compose-Konfiguration teilen. |
| OAuth, Recovery, CSRF (#85, #34) | Erfolgreicher Login ist kein Negativtest für State, Ablauf, Replay, Einmal-Recovery, direkte HTTP/API- und CSRF-Pfade. | Bounded read pass mit getrennten Testidentitäten, gezielte Negativtests nur in isoliertem Kontext; keine produktiven Zugänge. |
| Rangmatrix und Rollen (#179, #37, #35) | GUI-Sperren und tatsächliche Roster-/Rangübergänge gemeldet. Keine isolierte HTTP-409-Laufzeitbeweisführung (gültiger Owner, CSRF, Revision; beide Gates), kein unabhängiger Revisionsvergleich/Outage-Recovery-/stale-refresh-Nachweis, keine unabhängige Prüfung separater Rollenidentitäten. | Beide HTTP-Sperren und unveränderte Rechte/Revisionszustände nachweisen, fehlgeschlagenen/alten Refresh und Recovery kontrolliert prüfen, direkte Negativpfade und berechtigungsübergreifende Checks. Keine Matrixaktivierung. |
| Datenschutz (#105) | Export ohne fremde Daten und Selbstlöschungsschutz gemeldet; tatsächliche Löschung eines entbehrlichen Kontos, Fremdexport-Negativtest und Verbleib externer Discord-Kopien/Aufbewahrung nicht belegt. | Ausschließlich dedizierte, disposable Konten; Dateninventar, Zugriff auf Fremdexport verweigert, Löschfolgen und Betreiber-Aufbewahrungsentscheidung dokumentieren. |
| Module und Schlüssel (#106, #79) | UI, einzelne direkte Zugriffe, Widerrufe und Datenerhalt gemeldet; vollständige Rollen-/HTTP/API-/Worker-/Cache-/ICS-Matrix, Legacy-/Cross-Guild-/Owner-/Claim-Negativpfade und Parallelität nicht belegt. | Kontrollierte Resttests gemäß Abnahmeplan; keine Aktivierung gesperrter Module, keine Entfernung bestehender Legacy-Pfade ohne Betreiberentscheidung. |
| Scanner und Betriebsentscheidungen (#85, #87) | CodeQL #6 High offen, Dependabot-Alerts deaktiviert, Security Policy/private Meldungen deaktiviert. | Alert nachvollziehbar disponieren und Betreiberentscheidungen zu kontinuierlichem Monitoring, Meldeweg und verbleibenden Risiken dokumentieren. Kein stillschweigendes Dismissal, keine automatische Releasefreigabe. |

Fehlender Nachweis bedeutet nicht nachgewiesener Softwarefehler. Solange die Isolation und Laufzeitidentität nicht belegt sind, keine weiteren zustandsverändernden Sicherheitsproben starten. Erst nach dokumentierter Reproduktion in sicherer Umgebung Änderungen mit Regressionen und normalem PR/CI-Verfahren vornehmen.

## Abschluss der Laufzeitprüfung (noch ausstehend)

Read-only Befehle im Staging-Checkout, keine vollständigen Umgebungsvariablen oder Zugangsdaten:

```sh
cd /opt/guildwatch-staging/repo
hostname
git rev-parse HEAD
cat VERSION
docker compose --profile discord ps
docker compose --profile discord config --services
curl -4 -fsS https://test.guildwatch.motrish.de/health
curl -4 -fsS -D - -o /dev/null https://test.guildwatch.motrish.de/login | grep -Ei '^(HTTP/|strict-transport-security:|content-security-policy:|x-content-type-options:|x-frame-options:|referrer-policy:|permissions-policy:)'
docker compose port guildwatch 8080
```

Befehle lokal ausführen und Ausgabe vor Weitergabe auf sensible Daten prüfen. Diese Ausgabe ist ein Baseline-Nachweis, kein Nachweis vollständiger Isolation oder aller Berechtigungsnegativtests. Header inhaltlich anhand des Abnahmeplans bewerten.

## Status und weitere Entwicklung

- Phase 2: technische Integration abgeschlossen; funktionale Teilabnahme gemeldet; Sicherheits-/Betreiberabnahme offen. Sieben P0-Issues bleiben offen (#85, #179, #35, #37, #105, #106, #79).
- [#246](https://github.com/Motrish/Guildwatch/issues/246): Ereignisgetriggerte Discord-Synchronisierung und 60-s-Fallback, Backlog.
- [#248](https://github.com/Motrish/Guildwatch/issues/248): Vereinfachung auf Gast (Einladung), Mitglied (verifizierter Gildencharakter), Organisation, Raidlead, Gildenlead, Administrator; keine Bindung an Gilden-/Discord-Ränge vorerst. Architektur-Backlog, keine Implementierung/Freigabe.
- Sämtliche Sperren bleiben bestehen: beide HTTP-409- und beide GUI-Rangmatrix-Sperren, Legendary-/Attunement-Tracker, AH `RUNTIME_READY=False` und Aktivierungs-/Receipt-/Worker-Gates, optionaler Cache deaktiviert, Release/Cutover gesperrt. Unabhängige ausdrückliche Freigabe erforderlich. Keine Produktivänderungen, kein Backup/DR.
