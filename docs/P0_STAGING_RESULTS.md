# Phase 2 – Sicherheits- und Staging-Abnahmestand

Stand: 21.12.2026 (Europe/Berlin; Laufzeitausgaben UTC). **Technische Integration bestanden; funktionale Betreiberabnahme 78/78 gemeldet; vollständige isolierte Sicherheitsabnahme nicht abgeschlossen. Keine Aktivierungs- oder Releasefreigabe.**

Dieses Protokoll ergänzt den [zentralen P0-Abnahmeplan](P0_STAGING_ACCEPTANCE.md), dessen Kriterien unverändert gelten. Es unterscheidet GitHub-verifizierte Nachweise, Betreiberberichte und ausstehende Nachweise. Keine produktiven Daten, Secrets oder personenbezogenen Testartefakte werden dokumentiert.

## Technische Nachweise

- [PR #245](https://github.com/Motrish/Guildwatch/pull/245), Merge [89b89a7a](https://github.com/Motrish/Guildwatch/commit/89b89a7a7875f37d3c0e5473c9940dd2d966fcb3), [Main-Push-CI #1290](https://github.com/Motrish/Guildwatch/actions/runs/50614825540): fünf erforderliche Jobs erfolgreich, 481 PostgreSQL-Tests sowie Chromium, Compose und Benchmark; [Asset-Audit #23](https://github.com/Motrish/Guildwatch/actions/runs/50614825518) erfolgreich.
- Zum Dokumentationsstand: [main 8d339bb8](https://github.com/Motrish/Guildwatch/commit/8d339bb895a8ce97572ac7db616e21408d0f9a62), [Push-CI #1310](https://github.com/Motrish/Guildwatch/actions/runs/50673785188) erfolgreich. Kein Nachweis, dass dieser SHA auf Staging läuft.
- #102 abgeschlossen: aktives BranchProtect-Ruleset, keine Bypässe, fünf Pflichtjobs; dokumentierter negativer Enforcement-Test #243. Keine Änderungen an Schutzregeln.
- [CodeQL](https://github.com/Motrish/Guildwatch/security/code-scanning): #2, #3, #7 automatisch geschlossen; noch ein offener High-Alert #6 (bnet_auth.py). Kontextprüfung dokumentiert in [#85](https://github.com/Motrish/Guildwatch/issues/85#issuecomment-7894214277); kein Dismissal und keine vollständige Entwarnung. Der SHA-256-Pfad betrifft u.a. zufällige OAuth-/Recovery-Bindungen und Konfigurationsfingerprints, nicht nachgewiesene Passwortauthentifizierung. Disposition bleibt offen.
- [Secret Scanning](https://github.com/Motrish/Guildwatch/security/secret-scanning): keine offenen/geschlossenen Alerts im geprüften Inventar. [Dependabot-Alerts](https://github.com/Motrish/Guildwatch/security/dependabot) deaktiviert; grüner dependency-audit ist kein Ersatz für laufende Alertüberwachung. Security Policy und private Vulnerability Reporting deaktiviert laut Owner-Inventar. Keine Einstellungen verändert.

## Funktionale Betreiberberichte

Alle folgenden Ergebnisse sind vom Betreiber als bestanden gemeldet, nicht unabhängig reproduziert. Der spätere Checkout-SHA und ausgewählte Containerdateien sind durch die unten dokumentierte Betreiber-Shell-Ausgabe belegt; keine individuelle SHA-Attestation pro früherem Test. Erfolgreicher Login über den HTTPS-Testhost, dedizierter Discord-Testbot/Server, Kontoverknüpfung, private Slash-Antwort und Raid-Veröffentlichung wurden zusätzlich gemeldet; diese Grundfunktionen sind nicht in den 78 Einzelkriterien enthalten.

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
| Laufzeitidentität und Proxy (#85) | Checkout-SHA, Version, Containerzustand, Health und HTTPS-Header belegt. HTTP /login liefert 200 statt HTTPS-Redirect; Trust Proxy=1, Backend direkt am Host veröffentlicht und erreichbar (Fehlerseite statt Health-JSON). | HTTPS-Redirect und vertrauenswürdige Proxy-/Backend-Grenze nachweisen; Fehlerursache separat klären. Keine eigenmächtige Hoständerung. Keine Secrets aus .env oder Compose-Konfiguration teilen. |
| OAuth, Recovery, CSRF (#85, #34) | Erfolgreicher Login ist kein Negativtest für State, Ablauf, Replay, Einmal-Recovery, direkte HTTP/API- und CSRF-Pfade. | Bounded read pass mit getrennten Testidentitäten, gezielte Negativtests nur in isoliertem Kontext; keine produktiven Zugänge. |
| Rangmatrix und Rollen (#179, #37, #35) | GUI-Sperren und tatsächliche Roster-/Rangübergänge gemeldet. Keine isolierte HTTP-409-Laufzeitbeweisführung (gültiger Owner, CSRF, Revision; beide Gates), kein unabhängiger Revisionsvergleich/Outage-Recovery-/stale-refresh-Nachweis, keine unabhängige Prüfung separater Rollenidentitäten. | Beide HTTP-Sperren und unveränderte Rechte/Revisionszustände nachweisen, fehlgeschlagenen/alten Refresh und Recovery kontrolliert prüfen, direkte Negativpfade und berechtigungsübergreifende Checks. Keine Matrixaktivierung. |
| Datenschutz (#105) | Export ohne fremde Daten und Selbstlöschungsschutz gemeldet; tatsächliche Löschung eines entbehrlichen Kontos, Fremdexport-Negativtest und Verbleib externer Discord-Kopien/Aufbewahrung nicht belegt. | Ausschließlich dedizierte, disposable Konten; Dateninventar, Zugriff auf Fremdexport verweigert, Löschfolgen und Betreiber-Aufbewahrungsentscheidung dokumentieren. |
| Module und Schlüssel (#106, #79) | UI, einzelne direkte Zugriffe, Widerrufe und Datenerhalt gemeldet; vollständige Rollen-/HTTP/API-/Worker-/Cache-/ICS-Matrix, Legacy-/Cross-Guild-/Owner-/Claim-Negativpfade und Parallelität nicht belegt. | Kontrollierte Resttests gemäß Abnahmeplan; keine Aktivierung gesperrter Module, keine Entfernung bestehender Legacy-Pfade ohne Betreiberentscheidung. |
| Scanner und Betriebsentscheidungen (#85, #87) | CodeQL #6 High offen, Dependabot-Alerts deaktiviert, Security Policy/private Meldungen deaktiviert. | Alert nachvollziehbar disponieren und Betreiberentscheidungen zu kontinuierlichem Monitoring, Meldeweg und verbleibenden Risiken dokumentieren. Kein stillschweigendes Dismissal, keine automatische Releasefreigabe. |

Fehlender Nachweis bedeutet nicht nachgewiesener Softwarefehler. Solange die Isolation nicht belegt ist, keine weiteren zustandsverändernden Sicherheitsproben starten. Erst nach dokumentierter Reproduktion in sicherer Umgebung Änderungen mit Regressionen und normalem PR/CI-Verfahren vornehmen.

## Technische Laufzeitprüfung (Betreiber-Shell, 20.12.2026 UTC / 21.12.2026 CET)

Ausschließlich lesende Prüfungen (SQL BEGIN READ ONLY / ROLLBACK), keine Host-, Datenbank- oder Konfigurationsänderungen. Die Ausgaben wurden vom Betreiber geliefert und gegen den integrierten Quellcode abgeglichen; kein eigener SSH-Zugriff.

| Bereich | Ergebnis | Bewertung |
|---|---|---|
| Checkout | 89b89a7a7875f37d3c0e5473c9940dd2d966fcb3, Version 0.9.0-dev.1, git status ohne Ausgabe. [Push #1290](https://github.com/Motrish/Guildwatch/actions/runs/50614825540), [Push #1291](https://github.com/Motrish/Guildwatch/actions/runs/50640726746) und Asset-Audit #23 erfolgreich. | Bestandener Checkout- und CI-Abgleich, keine vollständige Image-Attestation. |
| Dienste | PostgreSQL, Web, Worker, Discord-Bot running; jeweils Restarts=0, OOMKilled=false; PG-Port nicht veröffentlicht. | Bestanden. |
| HTTPS | Health JSON status ok, Version 0.9.0-dev.1; Login HTTP 200; gültiges TLS-Zertifikat bis 19.03.2027, HSTS max-age=31536000, nosniff, DENY, no-referrer, private/no-store, CSP entsprechend live_qa.py. | Bestanden für diesen HTTPS-Pfad. |
| Plain HTTP / Proxy | HTTP /login liefert 200 ohne Location; GUILDWATCH_TRUST_PROXY=1; Web-Port am Host direkt veröffentlicht; direkter Health-Aufruf liefert Internal Server Error HTML (numerischer HTTP-Status nicht mit ausgegeben). | **Nicht bestanden**: Redirect fehlt; Proxygrenze nicht nachgewiesen. Fehlerseite ist kein Zugriffsschutz. |
| Rangmatrix/AH | Beide unbedingten abort(409) im Checkout (portal.py 1691/1709), GUI und Review-Controls disabled, AH RUNTIME_READY=False, beide Konfliktpfade vorhanden. SHA256-Ausgaben für portal.py, beide Rangmatrix-Templates, auctionhouse/settings.py und quest_tracker.py im Webcontainer und Checkout jeweils identisch (5/5). | Quellcode-/Container-Dateivergleich bestanden, keine mutierende HTTP-409-Prüfung. Tracker- und Releasefreigaben bleiben gesperrt; keine vollständige Image-Attestation. |
| Optionaler Cache | Compose-Dienstliste ausschließlich postgres, worker, discord-bot, guildwatch. | Kein optionaler Cache-Dienst konfiguriert; kein vollständiger Nachweis externer Cacheverbindungen. |
| PostgreSQL | 17.12, transaction_read_only=on. | Bestanden. |
| Worker | Web und Worker external; 5/5 Jobs armory, items, quests, raid-series, recipes jeweils OK, failures=0, last_success belegt, kein AH-Job-Eintrag. Snapshot am 20.12.2026 ca. 23:03 UTC. | Bestanden für den beobachteten Zeitpunkt, kein Nachweis aller Worker-Negativpfade. |
| Fehlerprotokoll | Letzte 2 h: 3 AttributeError- und 2 werkzeug.exceptions.SecurityError-Treffer, 5 Traceback-Treffer; keine Treffer der gewählten Fehlermuster bei Worker, Bot, PG. | Web-Fehlerursache offen; Trefferzahlen sind keine unabhängigen Incident-Zahlen. Kein behaupteter Fix. |
| Discord | Zwei protokollierte Gateway-Verbindungen; Container running. | Verbindungsnachweis und stabile Containerlaufzeit; kein kontinuierlicher Gateway-Status belegt. |

### Nachverfolgung des Webfehlers

Direkter Backend-Health-Aufruf lieferte eine generische Internal-Server-Error-Seite; die gefilterten Logklassen legen einen Fehler im Host-/Fehlerbehandlungspfad nahe, belegen jedoch keine Kausalität. Noch benötigte Diagnose: zeitlich zugeordnete Traceback-Dateinamen/Funktionsnamen/Zeilennummern und Exception-Klassen (keine Request-Header, URLs, Rohdaten oder Tokens). Nach Reproduktion separater Regressionstest und normaler PR; weder Trusted Hosts noch Proxy-/HTTPS-Schutz abschwächen. HTTP-Redirect ist ein Betreiber-Konfigurationsbefund, keine nachgewiesene App-Ursache. Keine weiteren direkten Probes außerhalb des Testhosts.

## Status und weitere Entwicklung

- Phase 2: technische Integration abgeschlossen; funktionale Teilabnahme gemeldet; Sicherheits-/Betreiberabnahme offen. Sieben P0-Issues bleiben offen (#85, #179, #35, #37, #105, #106, #79).
- [#246](https://github.com/Motrish/Guildwatch/issues/246): Ereignisgetriggerte Discord-Synchronisierung und 60-s-Fallback, Backlog.
- [#248](https://github.com/Motrish/Guildwatch/issues/248): Vereinfachung auf Gast (Einladung), Mitglied (verifizierter Gildencharakter), Organisation, Raidlead, Gildenlead, Administrator; keine Bindung an Gilden-/Discord-Ränge vorerst. Architektur-Backlog, keine Implementierung/Freigabe.
- Sämtliche Sperren bleiben bestehen: beide HTTP-409- und beide GUI-Rangmatrix-Sperren, Legendary-/Attunement-Tracker, AH `RUNTIME_READY=False` und Aktivierungs-/Receipt-/Worker-Gates, optionaler Cache deaktiviert, Release/Cutover gesperrt. Unabhängige ausdrückliche Freigabe erforderlich. Keine Produktivänderungen, kein Backup/DR.
