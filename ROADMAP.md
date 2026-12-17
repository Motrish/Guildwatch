# Guildwatch Roadmap

Stand der Integrationsprüfung: 17.12.2026. Geprüfter `main`: [`e677ac6`](https://github.com/Motrish/Guildwatch/commit/e677ac64ae9e993a55b402d4cad394d66a74dcf3).
GitHub Issues bleiben verbindlich; diese Momentaufnahme trennt Codeintegration, CI, Live-Abnahme und Betreiberfreigabe.

## Produktziel
Single-Guild-Selfhosting für WoW Forever. GUI-Setup und Control Center, Battle.net als einzige Web-Authentifizierung, automatische Charakter-/Gildenidentität, optionale Discord- und Warcraft-Logs-Module, native Raidplanung, persönliche Dashboards, lokale Website-Assets. Keine verpflichtenden Addons oder externen Browser-CDNs.

## Statusübersicht

GitHub meldete bei der Abfrage 69 offene und 20 geschlossene Issues. Der [offene Backlog auf GitHub](https://github.com/Motrish/Guildwatch/issues?q=is%3Aissue+is%3Aopen) ist maßgeblich; die ältere Detailtabelle unten bleibt eine Referenz für Akzeptanzkriterien.

**Implementiert** bedeutet: Funktion bzw. Prüfgrundlage im Repository vorhanden, nicht produktiv abgenommen. Teilimplementiert bezeichnet eine noch unvollständige Lösung oder einen nicht erfüllten technischen Nachweis. Live-Nachweis offen bedeutet bestehende Funktion, aber fehlende dokumentierte Abnahme. CI ist kein Ersatz für echte OAuth-/Discord-/Host-Tests.

| Arbeit | Technischer Stand | Verbleibende Abnahme |
|---|---|---|
| [#102](https://github.com/Motrish/Guildwatch/issues/102#issuecomment-7790681035) · Integrationsschutz | GitHub meldet inzwischen `protected=true` durch das aktive Ruleset `BranchProtect`. Der klassische Endpunkt meldet weiterhin HTTP 404; der Merge-Guard verweigert den Dry-Run. | Klassische Schutzregel gemäß [Merge-Policy](docs/MERGE_POLICY.md) und serverseitiger Negativtest. Bis dahin keine Merges. |
| [#218](https://github.com/Motrish/Guildwatch/pull/218) · öffentliche Asset-Quellen, Tracker #215–217 | Auf `main`: [Server-Push-CI](https://github.com/Motrish/Guildwatch/actions/runs/49938385359) mit 479 Tests und allen fünf Pflichtjobs; [Asset-Audit](https://github.com/Motrish/Guildwatch/actions/runs/49938385321) ausgeführt. | Blizzard-Profildaten beider Fraktionen, spätere Taldramir-Flags, echte BWL-/Naxx-Anforderungen und authentifizierte Medien separat nachweisen. |
| [#214](https://github.com/Motrish/Guildwatch/pull/214), [#223](https://github.com/Motrish/Guildwatch/pull/223) · Rangmatrix #179 | #214 ist mit [grüner Push-CI](https://github.com/Motrish/Guildwatch/actions/runs/49854686303) integriert. #223 ergänzt Notfalleindämmung, private Discord-Anmeldungen und ICS-Regressionen; [PR-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941564739) und [Branch-Push-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941555811) für `ed3ffb4` bestanden. | Merge-Schutz, Zielhost mit frischen Nachweisen, echte Recovery-Probe, Entscheidung zur externen Veröffentlichung und separate Aktivierungsfreigabe. Beide HTTP-Mutationen und beide GUI-Bestätigungen bleiben gesperrt. |
| [#219](https://github.com/Motrish/Guildwatch/pull/219) · Asset-Fallbacks #215 | [PR-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941510179) und [Branch-Push-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941499731) für `ff3f687` bestanden. [Auditbericht](https://github.com/Motrish/Guildwatch/actions/runs/49941510219) mit erreichbaren Quellen für 42/42 Tracker-Referenzen, gleichzeitig 93 HTTP-403-Antworten der generischen Blizzard-Route. | Originalgrafiken im Spielclient und authentifizierte Provider separat abnehmen. |
| [#220](https://github.com/Motrish/Guildwatch/pull/220) · importierte Raidlisten #46 | Vier Chromium-Fixture-Ansichten bei 390/768/1280/1920 px mit 1/2/3/4 Spalten gesichtet. [PR-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941507869) und [Branch-Push-CI](https://github.com/Motrish/Guildwatch/actions/runs/49941499178) für `5e3f310` bestanden einschließlich Compose. | Merge-Guard; #46 bleibt für echte Touch-/Live-QA offen. |
| [#224](https://github.com/Motrish/Guildwatch/pull/224) · Dashboard #222 | Draft auf bestehendem Feature-Branch; Beobachtungshistorie und kleiner belegter Forever-Rezeptkatalog vorhanden. | Vollständige Quellen-/ID-Abdeckung, Rechte-, Browser- und Integrationsabnahme. |
| [#166](https://github.com/Motrish/Guildwatch/pull/166) · private Anmeldenotiz #156 | Alter PR mit Konflikten in gemeinsam genutzten Signup-, Discord- und UI-Dateien. | Nach #223 auf aktuellem `main` integrieren, additive Migration koordinieren und Datenschutz prüfen. |
| [#226](https://github.com/Motrish/Guildwatch/pull/226) · Onyxia #217 | Ergänzt den belegten Forever-Horde-Einstieg `98325` und prüft, dass er keine Attunement-Fertigstellung auslöst. | Authentifizierte Blizzard-Profile beider Fraktionen; keine belegten Anforderungen für BWL/Naxx. |
| [#210](https://github.com/Motrish/Guildwatch/pull/210), [#221](https://github.com/Motrish/Guildwatch/pull/221) · Recovery #48/#176 | Integriert; [Push-CI #1087](https://github.com/Motrish/Guildwatch/actions/runs/49887663847) bestätigt isolierte Wiederherstellung mit 84 geprüften Tabellen. | Unabhängiger Ersatzhost, Ziel-ACLs, Schlüsselhinterlegung, RPO/RTO und repräsentative Last. Externe Uptime-Überwachung ist kein Abnahmekriterium. |

Weitere technische Fixes sind bereits integriert: Setup-Feedback [#148](https://github.com/Motrish/Guildwatch/pull/148)/[#149](https://github.com/Motrish/Guildwatch/pull/149) für #147, Raidplan-Lesepfad [#161](https://github.com/Motrish/Guildwatch/pull/161) für #150 und Serien-Paralleltests [#162](https://github.com/Motrish/Guildwatch/pull/162) für #151. Die historischen Live-Befunde wurden damit nicht auf einem Zielhost nachgestellt.

## Priorisierte Restarbeiten und Abhängigkeiten

Reihenfolge ist eine Arbeitsplanung, keine Änderung der Issue-Prioritäten. Unabhängige Arbeiten dürfen parallel erfolgen.

1. **P0 / Integrationsschutz:** #102. Entwicklung und PR-CI laufen weiter; der fehlende serverseitige Schutz blockiert den Merge.
2. **P1 / Sicherheit, Installation und Datenintegrität:** #85, #106, #105, #33, #34, #35, #37, #45, #48, #107, #47. Isolierte Testinstanz mit frischer und historischer Installation, echten Testkonten und separatem Restore-Host. #75–#79 und #80 nach Abhängigkeiten darin validieren; keine produktive Migration ohne Freigabe.
3. **P1 / Warcraft Logs und bestätigte Lootdrops:** #54 authentifizierter Forever-Probe zuerst; danach #55, #56, dann #57/#58/#59, #60 nach #57 und #67 nach #59. Keine fiktiven Rankings oder Drops; optionales Modul deaktiviert ohne Netzaufrufe. Wenn API-Verifikation scheitert, dokumentierte Betreiberentscheidung über Scope/Verschiebung statt erfundener Daten.
4. **P1 / Discord und Raidplanung:** #41–#44, #40, #61–#66, #68. Rollen/Nicknames/DM opt-in; echte Testgilde, minimale Bot-Rechte, keine produktiven Discord-Änderungen ohne Freigabe. #64/#68 mit #80 koordinieren.
5. **P1/P2 / Website und Datenqualität:** #38/#39/#46 sowie #69–#74. Reale Armory-Daten, alle Klassen, Sprachen, responsive Ansichten, Barrierefreiheit und Rechte. #81 Benchmark messen, dann #86 App-Performance; keine DB-Umstellung ohne Messergebnisse.
6. **Releasevorbereitung:** #82–#84, #108; unabhängige Installation, getesteter signierter Updatepfad, Changelog und Upgrade-/Rollback-Hinweise. #109 erst nach Nachweis der Integration, nur Löschvorschläge.
7. **1.0:** #87 erst nach dokumentierten QA-, Security-, Installations-, Upgrade- und Recovery-Nachweisen, erfolgreicher Push-CI, signiertem Release und ausdrücklicher Betreiberfreigabe. Offene P1 nur mit expliziter dokumentierter Verschiebung.

## Historische Detailübersicht (14.12.2026)

| Issue | Priorität | Stand | Nachweis / Grundlage | Nächster konkreter Schritt |
|---|---|---|---|---|
| [#102](https://github.com/Motrish/Guildwatch/issues/102) [P0][INT-02] Merge-Regeln und verpflichtende CI absichern | undefined | Teilimplementiert | PR #112; negativer CI-Test #113 | Betreiberaufschub: Ruleset/Branch Protection aktivieren, wirksame Regeln und Negativtest belegen; vor Release zwingend. |
| [#33](https://github.com/Motrish/Guildwatch/issues/33) [0.8][P1][QA-01] Neuinstallation einer Gildeninstanz abnehmen | undefined | Live-Nachweis offen | Setup vorhanden; #133 | Frischer Host, HTTPS, echtes Battle.net und SHA-Nachweis; abgehakte Checkliste allein reicht nicht. |
| [#34](https://github.com/Motrish/Guildwatch/issues/34) [0.8][P1][QA-02] Battle.net-Login mit neuen Benutzern und Recovery abnehmen | undefined | Live-Nachweis offen | Battle.net-Login vorhanden | Registrierungsmodi, Recovery und Negativfälle mit echten Konten. |
| [#35](https://github.com/Motrish/Guildwatch/issues/35) [0.8][P1][QA-03] Gildeneintritt und -austritt synchronisieren | undefined | Live-Nachweis offen | Roster/Charakter-Sync vorhanden | Eintritt/Austritt, Rechteentzug und Cachefehler prüfen. |
| [#37](https://github.com/Motrish/Guildwatch/issues/37) [0.8][P1][QA-04] Gildenrangwechsel und Berechtigungen abnehmen | undefined | Live-Nachweis offen | Rollenverwaltung; #114, #140 | Ränge und direkte HTTP-Zugriffe mit echten Rollen abnehmen. |
| [#38](https://github.com/Motrish/Guildwatch/issues/38) [0.8][P1][QA-05] Vollständigkeit des Berufsimports kontrollieren | undefined | Live-Nachweis offen | Berufsimport vorhanden | Armory-Stichprobe, Abdeckung, API-Budget und Fehler-Recovery. |
| [#39](https://github.com/Motrish/Guildwatch/issues/39) [0.8][P1][QA-06] Alle Klassen und Talentbäume abnehmen | undefined | Live-Nachweis offen | Talentansicht vorhanden | Alle Klassen, beide Gruppen, leere Bäume und mobile Darstellung. |
| [#40](https://github.com/Motrish/Guildwatch/issues/40) [0.8][P1][QA-07] Main-/Offspec-Standard bei Raid-Anmeldungen prüfen | undefined | Live-Nachweis offen | Main-/Offspec-Auswahl vorhanden | Website/Discord-Defaults und unveränderte Altantworten. |
| [#41](https://github.com/Motrish/Guildwatch/issues/41) [0.8][P1][QA-08] Discord OAuth mit echtem Account abnehmen | undefined | Live-Nachweis offen | Discord OAuth vorhanden | Echte App, Link/Unlink, Konflikte, Tokenrotation. |
| [#42](https://github.com/Motrish/Guildwatch/issues/42) [0.8][P1][QA-09] Discord Raid-Anmeldungen produktiv abnehmen | undefined | Live-Nachweis offen | Discord-Raidboard; #121–#123 | Parallele Anmeldungen, Rechte, Neustart, keine Reactions. |
| [#43](https://github.com/Motrish/Guildwatch/issues/43) [0.8][P1][QA-10] Discord Klassen-, Rollen- und Spezialisierungsicons prüfen | undefined | Live-Nachweis offen | Klassen-/Rollen-/Spec-Icons vorhanden | Echte Embeds, Emoji-Fallback und Upload-Deduplizierung. |
| [#44](https://github.com/Motrish/Guildwatch/issues/44) [0.8][P1][QA-11] Raid-Erinnerungen, Limits und Ersatzbank abnehmen | undefined | Live-Nachweis offen | PR #119–#121, #123, #130 | Limits, Ersatzbank, DM-Deduplizierung, Serien und Zeitzonen. |
| [#45](https://github.com/Motrish/Guildwatch/issues/45) [0.8][P1][QA-12] Same-Origin-Assets produktiv prüfen | undefined | Live-Nachweis offen | Same-origin-Asset-Konzept und Browserregressionen | Netzwerkaufzeichnung aller Seiten, Proxy-Negativfälle, Cache-Ausfall. |
| [#46](https://github.com/Motrish/Guildwatch/issues/46) [0.8][P1][QA-13] Mobile und responsive Darstellung aller Seiten abnehmen | undefined | Live-Nachweis offen | Responsive UI und Browserregressionen | 375/768/1280/1920/2560 px (1920 px Inhaltsmaximum), Full-HD-Layoutregressionen, reale Touchgeräte, Tastatur/Fokus. |
| [#47](https://github.com/Motrish/Guildwatch/issues/47) [0.8][P1][QA-14] Signierte automatische Serverupdates live abnehmen | undefined | Live-Nachweis offen | PR #135–#138; RSA-Updater vorhanden | Isolierter Host: gültige/ungültige Signatur, CI-/Health-Fehler, Rollback. |
| [#48](https://github.com/Motrish/Guildwatch/issues/48) [0.8][P1][QA-15] Backup und Wiederherstellung produktiv testen | undefined | Live-Nachweis offen | PR #115, #142 | Separater Restore-Host, DB/Config/Secrets, RPO/RTO messen. |
| [#54](https://github.com/Motrish/Guildwatch/issues/54) [0.9][P1][WCL-01] Warcraft Logs API über Control Center konfigurieren | undefined | Teilimplementiert | PR #89: GUI, OAuth, Probe | Authentifizierten öffentlichen Forever-Testreport verifizieren; blockiert #55. |
| [#55](https://github.com/Motrish/Guildwatch/issues/55) [0.9][P1][WCL-02] Warcraft Logs Reports automatisch Gilde und Charakteren zuordnen | undefined | Entwicklung offen | Kein abgenommener Import belegt | Nach #54: stabile IDs, budgetierter idempotenter Import, sichere Actor-Zuordnung. |
| [#56](https://github.com/Motrish/Guildwatch/issues/56) [0.9][P1][WCL-03] Raidberichte und Bosskills anzeigen | undefined | Entwicklung offen | Abhängig von #55 | Reportliste, Encounter, Kill/Wipe, Rechte. |
| [#57](https://github.com/Motrish/Guildwatch/issues/57) [0.9][P1][WCL-04] DPS-, HPS- und Parse-Auswertungen anzeigen | undefined | Entwicklung offen | Abhängig von #55/#56 | DPS/HPS/Parses aus belegten Quellen, fehlende Werte markieren. |
| [#58](https://github.com/Motrish/Guildwatch/issues/58) [0.9][P1][WCL-05] Raidprogression der Gilde darstellen | undefined | Entwicklung offen | Abhängig von #56 | Deduplizierter Raidprogress und Reportlinks. |
| [#59](https://github.com/Motrish/Guildwatch/issues/59) [0.9][P1][WCL-06] Warcraft Logs Reports mit Kalenderevents verknüpfen | undefined | Entwicklung offen | Abhängig von #55/#56 | Auditierte Kalenderzuordnung, Mehrdeutigkeit manuell auflösen. |
| [#60](https://github.com/Motrish/Guildwatch/issues/60) [0.9][P1][WCL-07] Charakterbezogene Raid-Historie integrieren | undefined | Entwicklung offen | Abhängig von #55–#57 | Charakter-Raid-Historie mit bestätigten Actor-IDs. |
| [#61](https://github.com/Motrish/Guildwatch/issues/61) [0.9][P1][DISC-01] Discord-Rollen anhand von Gildenrängen synchronisieren | undefined | Implementiert, Abnahme offen | PR #117 | Opt-in Rollenabgleich live mit minimalen Rechten und Dry-run. |
| [#62](https://github.com/Motrish/Guildwatch/issues/62) [0.9][P1][DISC-02] Discord-Nickname optional mit Main-Charakter synchronisieren | undefined | Implementiert, Abnahme offen | PR #118 | Opt-in Nickname-Sync und manuelle Overrides live. |
| [#63](https://github.com/Motrish/Guildwatch/issues/63) [0.9][P1][DISC-03] Persönliche Raid-Erinnerungen per Discord-DM | undefined | Implementiert, Abnahme offen | PR #119 | DM-Zustellung, Opt-in, Deduplizierung und Fehlerfälle. |
| [#64](https://github.com/Motrish/Guildwatch/issues/64) [0.9][P1][DISC-04] Automatisch wiederkehrende Raidserien | undefined | Implementiert, Abnahme offen | PR #120/#130 | Serien, Standard 7 Tage (1–365), DST, Ausnahmen, Neustart; #44/#80. |
| [#65](https://github.com/Motrish/Guildwatch/issues/65) [0.9][P1][DISC-05] Erweiterte Aufstellungsplanung für Raidleiter | undefined | Implementiert, Abnahme offen | PR #121 | Entwurf/Publikation, Limits und konkurrierende Signups. |
| [#66](https://github.com/Motrish/Guildwatch/issues/66) [0.9][P1][DISC-06] Main und Twinks im Discord-Raidboard gruppieren | undefined | Implementiert, Abnahme offen | PR #122 | Main/Twink-Gruppierung ohne zusätzliche Teilnehmer oder private Daten. |
| [#67](https://github.com/Motrish/Guildwatch/issues/67) [0.9][P1][LOOT-01] Tatsächliche Lootdrops mit Boss und Raid verknüpfen | undefined | Entwicklung offen | Armory-Beobachtungen sind keine bestätigten Drops | Nach #55/#56/#59: belastbare Lootquelle oder auditierte manuelle Erfassung. |
| [#68](https://github.com/Motrish/Guildwatch/issues/68) [0.9][P1][RAID-01] Visuelle Raidaufstellung mit Gruppen 1–8 und Drag-and-drop | undefined | Implementiert, Abnahme offen | PR #123 | 8 Gruppen à 5, Drag-and-drop, Tastatur/Touch und Rechte live. |
| [#69](https://github.com/Motrish/Guildwatch/issues/69) [0.9][P2][BIS-01] Wunschlisten um BiS-Listen und Itemprioritäten erweitern | undefined | Implementiert, Abnahme offen | PR #124 | Private Spec-BiS-Listen, Itempriorität und Datenqualität. |
| [#70](https://github.com/Motrish/Guildwatch/issues/70) [0.9][P2][CHAR-01] Historische Ausrüstungs- und Statistikentwicklung erweitern | undefined | Implementiert, Abnahme offen | PR #125 | Historische Vergleiche, Aufbewahrung, Lücken und API-Budget. |
| [#71](https://github.com/Motrish/Guildwatch/issues/71) [0.9][P2][ADMIN-01] Systemdiagnose und Synchronisationsübersicht im Control Center | undefined | Implementiert, Abnahme offen | PR #126 | Diagnosewerte auf realer Instanz und Worker-Fehlerfälle prüfen. |
| [#72](https://github.com/Motrish/Guildwatch/issues/72) [0.9][P2][I18N-01] Deutsch/Englisch und Armory-Lokalisierung vollständig umsetzen | undefined | Implementiert, Abnahme offen | PR #127 | Dynamische DE/EN-Texte und Armory-Lokalisierung vollständig prüfen. |
| [#73](https://github.com/Motrish/Guildwatch/issues/73) [0.9][P2][WEB-01] Öffentliche Gildenstartseite individuell konfigurieren | undefined | Implementiert, Abnahme offen | PR #128 | Öffentliche Startseite, Opt-in, Privacy, mobile Darstellung. |
| [#74](https://github.com/Motrish/Guildwatch/issues/74) [0.9][P2][WEB-02] Weitere Farbtemplates und individuelle Akzentfarben | undefined | Implementiert, Abnahme offen | PR #129 | Sechs Themes, Kontrast, Akzente und echte Geräte prüfen. |
| [#75](https://github.com/Motrish/Guildwatch/issues/75) [0.8][P2][TECH-01] Docker-Service guildsync migrationssicher umbenennen | undefined | Implementiert, Abnahme offen | PR #135 | Manueller Servicewechsel auf Testhost; Projekt/Volume bewahren, Rollback. |
| [#76](https://github.com/Motrish/Guildwatch/issues/76) [0.8][P2][TECH-02] GUILDSYNC-Umgebungsvariablen auf GUILDWATCH migrieren | undefined | Implementiert, Abnahme offen | PR #136 | Variableninventar, alte/neue .env und Konflikte in realer Umgebung. |
| [#77](https://github.com/Motrish/Guildwatch/issues/77) [0.8][P2][TECH-03] Veraltete Repositorynamen und Checkout-Pfade korrigieren | undefined | Implementiert, Abnahme offen | PR #137 | Canonical origin, Legacy-Aliase, Signaturkompatibilität und #47. |
| [#78](https://github.com/Motrish/Guildwatch/issues/78) [0.8][P2][TECH-04] Alte Domain- und URL-Beispiele aktualisieren | undefined | Implementiert, Abnahme offen | PR #138 | HTTPS, DNS/OAuth/ICS-Kompatibilität; kein Live-Domainwechsel erfolgt. |
| [#79](https://github.com/Motrish/Guildwatch/issues/79) [0.8][P2][TECH-05] Legacy-Viewer-Keys und Rechtepfade überprüfen | undefined | Teilimplementiert | PR #140: Inventar, Threat Model, Tests | Legacy-Zugriffspfade live prüfen; Entfernung nur nach #34/#37 und Freigabe. |
| [#80](https://github.com/Motrish/Guildwatch/issues/80) Kalenderdatenübernahme | – | Entfällt | Neuinstallation ohne Bestandsdaten | Keine Übernahme erforderlich |
| [#81](https://github.com/Motrish/Guildwatch/issues/81) Datenbanklast und Sicherung | – | PostgreSQL | PR #184 | Wiederherstellung auf dem Zielhost prüfen |
| [#82](https://github.com/Motrish/Guildwatch/issues/82) [0.9.5][P1][REL-01] Versionierung und GitHub-Releaseprozess etablieren | undefined | Implementiert, Abnahme offen | PR #131 | Release-Candidate-Workflow real ausführen, Signatur und Artefakt prüfen. |
| [#83](https://github.com/Motrish/Guildwatch/issues/83) [0.9.5][P1][DOC-01] Vollständige Installations- und Konfigurationsdokumentation schreiben | undefined | Implementiert, Abnahme offen | PR #132/#138 | Unabhängige Installation nach Anleitung und letzte Korrekturen. |
| [#84](https://github.com/Motrish/Guildwatch/issues/84) [0.9.5][P1][REL-02] Installationsprozess für fremde Gilden vereinfachen | undefined | Implementiert, Abnahme offen | PR #133 | Fresh-host-Setup und Recovery anhand #33 abnehmen. |
| [#85](https://github.com/Motrish/Guildwatch/issues/85) [0.9.5][P1][SEC-01] Sicherheitsprüfung vor Public Release durchführen | undefined | Prüfung offen | CI-Security-Checks und #140/#114 vorhanden | Vollständiges Threat Model, Findings priorisieren, beheben und nachtesten. |
| [#86](https://github.com/Motrish/Guildwatch/issues/86) [0.9.5][P2][PERF-01] Performance vor Public Release optimieren | undefined | Prüfung offen | PR #142 als Teilgrundlage | App-Baseline/p95, kalter/warmer Cache, SQL/API/Browser; nur belegte Engpässe optimieren. |
| [#87](https://github.com/Motrish/Guildwatch/issues/87) [1.0][P1][REL-03] Guildwatch 1.0 Public Release abnehmen | undefined | Freigabe offen | Releaseprozess vorhanden | Alle P1 erledigt oder ausdrücklich verschoben, signierter RC, Live-QA und Betreiberfreigabe. |
| [#105](https://github.com/Motrish/Guildwatch/issues/105) [P1][PRIV-01] Datenschutz und Benutzer-/Datenlöschung abnehmen | undefined | Implementiert, Abnahme offen | PR #116 | Testkonto-Export/-Löschung, Backups, Logs, Discord-Kopien und Betreiberhinweise. |
| [#106](https://github.com/Motrish/Guildwatch/issues/106) [P1][QA-17] Modulabschaltung und Rechteprüfung vollständig testen | undefined | Implementiert, Abnahme offen | PR #114 | Vollständige Modul-/Rollenmatrix live; direkte URL/API, Worker, Discord, Cache. |
| [#107](https://github.com/Motrish/Guildwatch/issues/107) [P1][QA-18] Upgrade- und Migrationsmatrix erstellen | undefined | Teilimplementiert | PR #115 | Historische Version, Upgrade-/Rollback-Matrix, isolierter Live-Host, #47/#48. |
| [#108](https://github.com/Motrish/Guildwatch/issues/108) [P2][DOC-02] README nach Migration konsolidieren | undefined | Implementiert, Abnahme offen | PR #138: README/Operator-Guides konsolidiert | Letzte Referenzprüfung nach Migration, Kompatibilitätswege validieren. |
| [#109](https://github.com/Motrish/Guildwatch/issues/109) [P2][INT-03] Alte Feature-Branches sicher bereinigen | undefined | Prüfung offen | Technische Integrationen in main | Branch-Ancestry/offene PRs prüfen; Löschvorschläge, Backup-Branches behalten; keine automatische Löschung. |

## Definition of Done
1. Issue-Akzeptanzkriterien und Abhängigkeiten geprüft; eigener Branch/PR, bei Wiederherstellung der vorhandenen gestapelten PRs ausnahmsweise gemeinsamer Integrations-PR.
2. Zielbranch main, Konflikte ohne Verlust anderer Änderungen aufgelöst; aktuelle Server CI vollständig grün, keine ausstehenden Pflichtprüfungen. Kein Force-Push.
3. Relevante Rechte-, Sicherheits-, Fehlerfall-, Migrations-, Sprach- und mobile Regressionstests; Dokumentation aktualisiert.
4. Commit/PR und Testergebnisse im Issue verlinken. Live-QA erfordert echte Testumgebung und anonymisierten Nachweis; Mock-CI ersetzt sie nicht.
5. Issue erst bei erfüllten Kriterien schließen. Keine destruktive Migration, Produktionssignatur, Veröffentlichung oder Löschung ohne entsprechende Betreiberfreigabe.


## PostgreSQL, Worker und optionaler Cache (15.12.2026)

PR #184 bündelt die Arbeiten aus #170, #171 und #173–#176. Guildwatch startet mit einer leeren PostgreSQL-Datenbank. Die Datenübernahme aus #172 entfällt. PostgreSQL-Schemaänderungen bleiben versioniert, damit spätere Updates vorhandene Installationen aktualisieren können.

- [Installation und Tests](docs/POSTGRESQL.md)
- [Hintergrundprozesse](docs/DEDICATED_WORKER.md) und [optionaler Cache](docs/PUBLIC_CATALOG_CACHE.md)
- [Lastmessungen](docs/POSTGRES_BENCHMARK.md) und [Wiederherstellung](docs/OPERATIONS.md)

Die Abnahme der produktiven Betriebsumgebung und des signierten Updaters bleibt separat.

### Technische Teilabnahme (15.12.2026)

- #170, #171 und #173 abgeschlossen; #172 wegen PostgreSQL-Neuinstallation geschlossen (entfällt).
- #174 abgeschlossen, Cache bleibt deaktiviert, da der gemessene Nutzen ausbleibt.
- Main nach PR #184: [4775647 / Push-CI #697](https://github.com/Motrish/Guildwatch/actions/runs/49493753054), 283 Tests ohne Skip, alle fünf Jobs erfolgreich.
- PR #187 behebt inkonsistente Rezept-Snapshots; [PR CI #706](https://github.com/Motrish/Guildwatch/actions/runs/49499408767) und [Push CI #705](https://github.com/Motrish/Guildwatch/actions/runs/49499399751) mit je 285 Tests ohne Skip erfolgreich. In main integriert als `db1315f`; dessen Push-CI separat prüfen.
- #175/#176 bleiben offen bis zu den ergänzenden Performance-Nachweisen und der getrennten Zielhost-Abnahme. Kein produktiver Cutover oder signiertes Release.
