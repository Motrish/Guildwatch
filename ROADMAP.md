# Guildwatch Roadmap

Stand: 2026-12-13. GitHub Issues sind die verbindliche Quelle für den aktuellen Status; diese Roadmap beschreibt Umfang, Reihenfolge und Abnahmebedingungen.

## Produktziel
Single-Guild-Selfhosting für WoW Forever. GUI-Setup und Control Center, Battle.net als einzige Web-Authentifizierung, automatische Charakter-/Gildenidentität, optionale Discord- und Warcraft-Logs-Module, native Raidplanung, persönliche Dashboards, lokale Website-Assets. Keine verpflichtenden Addons oder externen Browser-CDNs.

## P0 – Integration und Stabilität
- #100: fehlgeleitete Web-/Dashboard-Merges (#49–#53, #72–#74) über PR #101 nach main integriert (573b9e9); abschließende CI und Abnahme dokumentieren; WCL und Browser-Fix erhalten.
- #102: main und CI absichern. Keine Feature-Branch-Merges als Abschluss zählen.
- #99: Rezeptfilter während der Eingabe korrigieren; Regressionstest für Gilden- und Charakteransicht.
- #103: Abschlussnachweise prüfen, insbesondere #33, #34, #54. #34 und #54 bleiben bis Live-Verifikation offen.

## 0.8 – Stabilisierung
- QA #33–#35, #37–#48: Neuinstallation, Auth, Mitgliedschaft/Ränge, Berufe, Talente, Raidrollen, Discord, Same-Origin, Mobile, signierte Updates, Wiederherstellung.
- #75–#81: kompatible technische Migrationen, Legacy-Rechte/Kalender, SQLite/Backup. #48 vor produktiver Migration; #80 mit #44, #64, #68 koordinieren.
- #106–#107: Modul-/Rechtematrix und Upgrade-/Migrationsmatrix.

## 0.9 – Funktionen
- Dashboard #49–#53: Persistenz #51 und Registry #49 zuerst, danach Reihenfolge #50, Charakter/Raids #52, Statistiken #53.
- Warcraft Logs #54–#60: authentifizierter Forever-Probe vor #55; stabiler Reportimport vor Berichten, Auswertungen und Verknüpfungen. #67 erst mit belastbarer Lootquelle; keine Armory-Beobachtung als bestätigten Drop darstellen.
- Discord #61–#66, Raidgruppen #68: OAuth/Rechte und Live-Anmeldungen prüfen; #64/#68 mit #80 abstimmen. Rollen-/Nickname-Sync opt-in, minimale Bot-Berechtigungen.
- #69–#74: BiS, historische Charakterdaten, Diagnose, Lokalisierung, Startseite, Farbtemplates.

## 0.9.5 – Releasevorbereitung
- #82–#86: Versionierung, Dokumentation, fremde Installation, Security, Performance.
- #105: Datenschutz und Löschung; #108: konsolidierte README nach Migration; #109: Branch-Bereinigung erst nach Nachweis der Integration.

## 1.0 – Public Release
#87 erst nach dokumentierten QA-, Security-, Installations-, Upgrade- und Recovery-Nachweisen, erfolgreicher CI, signiertem Release und ausdrücklicher Betreiberfreigabe. Offene P1 nur mit expliziter dokumentierter Verschiebung.

## Definition of Done
1. Issue-Akzeptanzkriterien und Abhängigkeiten geprüft; eigener Branch/PR, bei Wiederherstellung der vorhandenen gestapelten PRs ausnahmsweise gemeinsamer Integrations-PR.
2. Zielbranch main, Konflikte ohne Verlust anderer Änderungen aufgelöst; aktuelle Server CI vollständig grün, keine ausstehenden Pflichtprüfungen. Kein Force-Push.
3. Relevante Rechte-, Sicherheits-, Fehlerfall-, Migrations-, Sprach- und mobile Regressionstests; Dokumentation aktualisiert.
4. Commit/PR und Testergebnisse im Issue verlinken. Live-QA erfordert echte Testumgebung und anonymisierten Nachweis; Mock-CI ersetzt sie nicht.
5. Issue erst bei erfüllten Kriterien schließen. Keine destruktive Migration, Produktionssignatur, Veröffentlichung oder Löschung ohne entsprechende Betreiberfreigabe.
