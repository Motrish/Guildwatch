# Guildwatch Roadmap

Stand: 2026-12-14. Geprüfter main-Commit: [3dfd580](https://github.com/Motrish/Guildwatch/commit/3dfd580f25cd285c9a7268ff112e5a1728f17762).
GitHub Issues bleiben verbindlich; diese Momentaufnahme trennt Codeintegration, CI, Live-Abnahme und Betreiberfreigabe.

## Produktziel
Single-Guild-Selfhosting für WoW Forever. GUI-Setup und Control Center, Battle.net als einzige Web-Authentifizierung, automatische Charakter-/Gildenidentität, optionale Discord- und Warcraft-Logs-Module, native Raidplanung, persönliche Dashboards, lokale Website-Assets. Keine verpflichtenden Addons oder externen Browser-CDNs.

## Statusübersicht

65 Issues: 10 geschlossen, 55 offen (1 P0, 38 P1, 16 P2 gemäß Issue-Titeln). Keine Prioritätsänderung oder Schließung durch diese Bestandsaufnahme.

| Status offener Issues | Anzahl |
|---|---:|
| Teilimplementiert | 6 |
| Live-Nachweis offen | 15 |
| Entwicklung offen | 7 |
| Implementiert, Abnahme offen | 23 |
| Prüfung offen | 3 |
| Freigabe offen | 1 |

**Implementiert** bedeutet: Funktion bzw. Prüfgrundlage im Repository vorhanden, nicht produktiv abgenommen. Teilimplementiert bezeichnet eine noch unvollständige Lösung oder einen nicht erfüllten technischen Nachweis. Live-Nachweis offen bedeutet bestehende Funktion, aber fehlende dokumentierte Abnahme. CI ist kein Ersatz für echte OAuth-/Discord-/Host-Tests.

Geschlossen: #49–#53 (Dashboard), #90 (Browser-Fixture), #99 (Rezeptfilter), #100 (Integration), #103 (Abschlussaudit), #104 (Roadmap). Die über #103 wieder geöffneten #33/#34/#54 bleiben offen.

Technische PRs #135, #136, #137, #138, #140, #141, #142 sind vollständig in main integriert und ihre Pre-Merge-CI bestand. Die abschließende Push-CI für 3dfd580 war bei der Bestandsaufnahme noch nicht registriert; nicht als bestanden zählen. Keine produktive Migration durchgeführt.

## Priorisierte Restarbeiten und Abhängigkeiten

Reihenfolge ist eine Arbeitsplanung, keine Änderung der Issue-Prioritäten. Unabhängige Arbeiten dürfen parallel erfolgen.

1. **P0 / Integrationsschutz:** #102 (Betreiberaufschub dokumentiert; Entwicklung unter manuell geprüftem SHA und vollständiger CI erlaubt; serverseitiger Schutz vor Release erforderlich). Main-Push-CI prüfen. Keine Force-Pushes oder ungeprüften Merges.
2. **P1 / Sicherheit, Installation und Datenintegrität:** #85, #106, #105, #33, #34, #35, #37, #45, #48, #107, #47. Isolierte Testinstanz mit frischer und historischer Installation, echten Testkonten und separatem Restore-Host. #75–#79 und #80 nach Abhängigkeiten darin validieren; keine produktive Migration ohne Freigabe.
3. **P1 / Warcraft Logs und bestätigte Lootdrops:** #54 authentifizierter Forever-Probe zuerst; danach #55, #56, dann #57/#58/#59, #60 nach #57 und #67 nach #59. Keine fiktiven Rankings oder Drops; optionales Modul deaktiviert ohne Netzaufrufe. Wenn API-Verifikation scheitert, dokumentierte Betreiberentscheidung über Scope/Verschiebung statt erfundener Daten.
4. **P1 / Discord und Raidplanung:** #41–#44, #40, #61–#66, #68. Rollen/Nicknames/DM opt-in; echte Testgilde, minimale Bot-Rechte, keine produktiven Discord-Änderungen ohne Freigabe. #64/#68 mit #80 koordinieren.
5. **P1/P2 / Website und Datenqualität:** #38/#39/#46 sowie #69–#74. Reale Armory-Daten, alle Klassen, Sprachen, responsive Ansichten, Barrierefreiheit und Rechte. #81 Benchmark messen, dann #86 App-Performance; keine DB-Umstellung ohne Messergebnisse.
6. **Releasevorbereitung:** #82–#84, #108; unabhängige Installation, getesteter signierter Updatepfad, Changelog und Upgrade-/Rollback-Hinweise. #109 erst nach Nachweis der Integration, nur Löschvorschläge.
7. **1.0:** #87 erst nach dokumentierten QA-, Security-, Installations-, Upgrade- und Recovery-Nachweisen, erfolgreicher Push-CI, signiertem Release und ausdrücklicher Betreiberfreigabe. Offene P1 nur mit expliziter dokumentierter Verschiebung.

## Vollständiger offener Backlog (55 Issues)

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
| [#46](https://github.com/Motrish/Guildwatch/issues/46) [0.8][P1][QA-13] Mobile und responsive Darstellung aller Seiten abnehmen | undefined | Live-Nachweis offen | Responsive UI und Browserregressionen | 375/768/1280 px, reale Touchgeräte, Tastatur/Fokus. |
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
| [#80](https://github.com/Motrish/Guildwatch/issues/80) [0.8][P2][TECH-06] Legacy-Kalenderdatenstrukturen auf native Struktur migrieren | undefined | Teilimplementiert | PR #141: Offline-Projektion auf Kopie | Vollständiges natives Schema, Integrationsmigration und ID-/ICS-Erhalt; #44/#48 und Freigabe. |
| [#81](https://github.com/Motrish/Guildwatch/issues/81) [0.8][P2][TECH-07] SQLite-Skalierbarkeit und Backupkonzept überprüfen | undefined | Teilimplementiert | PR #142: Benchmark-Werkzeug | Repräsentative Messungen DELETE/WAL, Engpässe, RPO/RTO und DB-Entscheidung. |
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


## PostgreSQL / Worker / optionaler Cache (15.12.2026)

| Phase | Issue | Abhängigkeiten | Status |
|---|---|---|---|
| 1 Datenbankschicht | #170 | Baseline #81/#86 parallel | In `main` über #177. |
| 2 PostgreSQL/Compose und SQL-Portierung | #171 | #170 | In `main` über #178, Push-CI #659. Produktive Umschaltung weiterhin gesperrt. |
| 3 Migration und Rollback | #172 | #171; #48/#107 | #181 mit Postgres-Import, Datenparität, Fehler-Injektion und isoliertem Restore. |
| 4 Worker | #173 | #171 | #182 mit Leases, PostgreSQL-Compose und Staleness-Diagnose. |
| 5 Redis/Valkey optional | #174 | #171/#173/#175 | #185. Der Cache bleibt nach der Latenzmessung deaktiviert. |
| 6 SQL/Frontend | #175 | #170; #86 | #183 begrenzt Katalogabfragen und lädt versionierte Assets. Vergleichsmessungen liegen vor. |
| 7 Lasttests/Betriebsfreigabe | #176 | #170–#173/#175; #174 optional | #184 kombiniert die Änderungen zur Abnahme. Lastmessung mit 100 bis 5.000 Charakteren und [Wiederherstellungsprobe](docs/SQLITE_OFFLINE_PREFLIGHT.md) mit 50.010 synthetischen Datensätzen. Zielhost-Messung, RPO/RTO und Betreiberfreigabe stehen aus. |

SQLite bleibt der Standard. Die Betreiberfreigabe für den produktiven Wechsel setzt die Abnahme auf dem Zielhost mit einer repräsentativen Kopie voraus. [Datenbankarchitektur](docs/DATABASE_MIGRATION.md)
