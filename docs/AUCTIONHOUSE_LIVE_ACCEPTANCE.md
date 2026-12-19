# AH Live-Abnahme (#229) — isolierte Vorbereitung

Referenz: technisch abgenommener Merge `ff1d76bad3163ffb18a7e2c7bf6332712bfe5352`,
[PR #230](https://github.com/Motrish/Guildwatch/pull/230), [Push-CI #1172](https://github.com/Motrish/Guildwatch/actions/runs/50420793370)
(432 Tests, PostgreSQL, Chromium, Compose, alle Pflichtchecks erfolgreich).

**Keine Aktivierungsfreigabe.** `auctionhouse.settings.RUNTIME_READY=False`, `DEFAULT.enabled=False`,
HTTP 409 am Aktivierungs-POST, kein AH-Worker-Thread, keine AH-Sichtbarkeit/API-Routen
im Betrieb. Unveränderte Rangmatrix- und Tracker-Sperren. Dieses Verfahren verändert weder Settings noch Daten.

## Isolationsgrenze

- Vertrauenswürdigen, auf den überprüften Commit fixierten Checkout auf einem separaten POSIX-Testhost/Container benutzen. Keine produktive Compose-Instanz, kein Mount von `/data`, keine produktive DB/Redis/Discord-Konfiguration, keine produktiven Volume- oder Netzwerkfreigaben. Keine `.env` übernehmen. Kein Worker/Gunicorn starten. Die Probe enthält absichtlich keine DB-Verbindung und gehört nicht zum App-Image.
- Eigenständige, vom Betreiber bereitgestellte Blizzard-Testanwendung (Server-zu-Server-Client-ID/Secret) und optional ein gesondertes KI-Testprojekt mit klaren Anbieter-Kosten-/Quota-Grenzen. Keine Schlüssel über Chat, CLI-Argumente, GitHub Issues/CI-Secrets oder Shell-History übertragen. Keine Produktionscredentials kopieren.
- Credentials ausschließlich als dedizierte, owner-only JSON-Datei außerhalb des Repositories anlegen (Linux, `umask 077`, `chmod 600`). Kein Symlink. Datei nach Bedarf außerhalb des Repos aufbewahren/entfernen und Testschlüssel nach Test widerrufen.
- Netzfreigaben ausschließlich für die konkret getesteten Anbieter/Hosts; HTTPS mit normaler Zertifikatsprüfung, keine Redirects. Keine HTTP-Debug-, Proxy- oder Packet-Capture-Protokolle mit Authorization-Headern. Bei 401/403/429/5xx, TLS- oder Parserfehlern abbrechen, nicht automatisch retryen oder auf alternative Hosts ausweichen.
- Den Repo-Commit separat protokollieren. Die JSON-Ergebnisse der Probe enthalten keine Keys, Tokens, Antworttexte, Roh-Auktionsdaten, Spieler- oder Auktion-IDs; nur Prüfstatus, UTC, aggregierte Marktwerte und Zähler. Die Probe beweist Transport und Parser, nicht Produktionsaktivierung.

## Ausführen — nacheinander, nie automatisch in CI

Aus Repository-Stamm, in einer separaten Python-Umgebung (Projekt-Abhängigkeiten installieren, keine anderen Dienste):

```sh
python -m pip install -r requirements.txt -r requirements-cache.txt
python -m scripts.ah_live_acceptance
```

Standard ist ausschließlich `plan_only`; keine Netzwerkaktivität, kein Lesen von Keys. Ohne `--execute` werden Live-Prüfungen verweigert. `--check` darf genau eine Prüfung wählen. Exit 0: der einzelne Probe-Transport war erfolgreich oder Plan; Exit 1: fehlgeschlagen; Exit 2: Prüfbelege liegen vor, manuelle Bewertung erforderlich. Kein Exit-Code ist eine Aktivierungsfreigabe (`activation_authorized=false` steht in jedem Bericht).

### 1. Blizzard OAuth, Markt, Zeitstempel, Item-Metadaten

Geschütztes JSON mit **genau** den Feldern `client_id`, `client_secret`; Werte aus dedizierter Testanwendung. Datei über einen lokalen Editor erstellen, nicht in der Shell-Kommandozeile mit Werten arbeiten.

```sh
python -m scripts.ah_live_acceptance --check blizzard --execute \
  --credentials-file /run/user/$(id -u)/gw-ah-blizzard-qa.json --sample-item 13444
```

- OAuth Client Credentials: exakt ein Versuch. Index, reguläre Auktionen und Commodities: der native `Blizzard.fetch`-Adapter, EU, Namespace `dynamic-forever-eu`, Ruleset 2, Haus 111; eindeutiger Alliance-Eintrag, keine Abfrage anderer Häuser. Ausgabe nur aggregiert, Preis in Integer-Kupfer. Nichtleere verwertbare Katalogstichprobe erforderlich.
- Native Item- und Media-Abfrage für exakt ein Katalog-Item (de_DE, en_GB). Fehlende Forever-Static-Daten als Fallback-Review behandeln, nicht durch Retail-Statistiken ersetzen; bestätigte Katalog-/Icon-Fallbacks prüfen. Insgesamt höchstens sieben feste Data-API-Abfragen plus einmal OAuth, kein Retry/Token-Refresh, keine Datenbank.
- Die Community-Quellen ordnen 111 dem normalen Alliance-Markt zu. Dass Ruleset 2 akzeptiert wird, beweist **nicht** allein den richtigen Markt: alle Rulesets können dieselben IDs zurückliefern, die Index-Bezeichnungen enthalten ggf. nur den Fraktionsnamen. Daher muss der Betreiber die Realm-/Fraktionsanzeige EU PvE Allianz und zeitnahe Ingame-Angebote für dieselbe Item-ID (Preis pro Einheit, Kupfer, Angebotsmenge, UTC und bekannte API-Verzögerung) abgleichen. Nur wenn die Werte nachvollziehbar übereinstimmen, die Zuordnung bestätigen; bei Differenz oder keiner Stichprobe erneut zu einem geeigneten Zeitpunkt manuell prüfen, nicht andere Häuser raten. Kein Ingame-Kauf/Verkauf nötig.
- `Last-Modified` muss für **beide** Marktressourcen vorhanden, parsebar, zeitzonenbezogen und plausibel sein; die Probe meldet den älteren Datenstand. Für aktuelle Empfehlungen muss er maximal 2 h alt und nicht unplausibel zukünftig sein. Eine aktuelle Empfangszeit allein genügt nicht. Fehlende Header oder veralteter Datenstand: fachliche Abnahme nicht bestanden, kein automatisches Unlock. Die Probe meldet selbst bei erfolgreicher API-Antwort `review_required`/Exit 2, damit ein rein technischer Erfolg nicht als Marktfreigabe gilt.

### 2. Blueposts/Hotfixes (öffentlich, optional)

```sh
python -m scripts.ah_live_acceptance --check news --execute
```

Bis zu 26 feste öffentliche Requests: Forum-Index, maximal 12 Themen mit möglichem Staff-Post-Nachladen, offizieller Hotfixartikel. Reale Erreichbarkeit, aktuelle Kategorie/Artikel-ID und Parsing durch die vorhandenen Collector-Funktionen; keine Beiträge ins Forum senden, keine Nutzerkommentare als Bluepost werten. Nur Zähler im Bericht. Wenn keine Staff-Posts oder keine Hotfix-Daten geliefert werden, manuell prüfen; erfolgreiche HTTP-Antwort ist kein Nachweis richtiger Einordnung. Falls Quellen geändert/verschoben: neue offizielle URL separat prüfen und die Implementierung korrigieren. `news_enabled` bleibt aus.

### 3. KI-Anbieter (optional, Kostenfreigabe separat)

Nur nach ausdrücklicher Genehmigung des Testprojekts, Modells und eines Ausgabenlimits durch den Betreiber. Kein KI-Aufruf erforderlich für die Grundfunktion des AH-Moduls. JSON-Datei mit genau `provider`, `model`, `api_key` (provider: openai/google/nvidia; nur der später vorgesehene Anbieter). Ein isolierter synthetischer JSON-Aufruf ohne Markt-, Benutzer- oder Nachrichteninhalte:

```sh
python -m scripts.ah_live_acceptance --check ai --execute --allow-paid-ai \
  --credentials-file /run/user/$(id -u)/gw-ah-ai-qa.json
```

Der Test begrenzt **eine** Anfrage und fordert maximal 128 Ausgabe-/Completion-Tokens an. Anbieter- und modellabhängige Gebühren können dennoch entstehen; das ist kein Euro-Limit. Modellkompatibilität, JSON-Ausgabe und tatsächliche Testprojekt-Abrechnung nachsehen. Keine Wiederholung bei Fehler oder leerer Ausgabe. Der Transporttest verwendet bewusst nicht das Produktions-`spend()`/DB-System und beweist nur Endpunkt/Key/Modell/Syntax, nicht die fachliche Marktanalyse. Erst nach kostenfreier Offline-Abnahme und genehmigter separater Staging-Provider-Abnahme (synthetische Markt- und Eventdaten, produktionsgleiche Validatoren, anonymisierte Ausgabe) kann KI eingeplant werden. Falls nicht benötigt: Provider `none`, keine Schlüssel, keine KI-Aufrufe.

## Aktivierungsvoraussetzungen (Stand PR #230 / CI #1172)

| Voraussetzung | Nachweis/Status |
|---|---|
| Reproduzierbarer `main`, fünf Pflichtprüfungen, keine Bypässe | Bestanden #1172; neuen QA-Commit separat prüfen. |
| Aktivierung und deaktivierter Default, HTTP 409, kein AH-Thread, keine AH-Routen für Unberechtigte | Quellcode, PostgreSQL-/Browserregressionen bestanden. Keine reale Aktivierung. |
| Genehmigte Site-Gilde, Realm exakt `Forever:EU:PvE:Alliance`, autorisierte Mitglieder/Owner/Admin; Modul nicht durch Rang/Modulkonfiguration deaktiviert | Code-Pfade `ah_scope`, `scheduler.runtime`, `settings.update`, Regressionen geprüft; tatsächliche Zielinstanz vor Freigabe über Einstellungen und Diagnose prüfen. |
| PostgreSQL gemeinsame DB, additive Tabellen, Deduplizierung, Backups/Rückfall | Technisch geprüft; für Zielinstanz isolierte Neuinstallation/Upgrade und Backup-Verfügbarkeit dokumentieren. Keine Produktionsmigration in dieser QA. |
| External worker aktiv, existierendes Lease-Verfahren, gemeinsame Blizzard-Minutenquote (3 Datenrequests je Capture, 8/min Hintergrundbudget), Fehlerisolation und Abschaltung | Regressionen bestanden; isoliertes Staging nachfolgend prüfen. Keine Parallel-Worker oder Scheduler starten. |
| Tatsächliche Blizzard-OAuth-Berechtigung, Markt-ID, beide Datenressourcen, Frische, DE/EN/Media | Probe vorbereitet; echte Testcredentials und separater Ingame-Beleg fehlen. |
| Zeitstempel-Vertrauen der produktiven Empfehlungen | Vorbereitung härtet die gemeinsame Frischeentscheidung für `views.fresh`, `jobs.report`/`item_jobs`, Referenzen, `db.timing_profile` und `events.window`: fehlende, veraltete oder unplausibel zukünftige Source-Zeitstempel können keine aktuellen Empfehlungen oder historischen Referenzen begründen. Historische Rohbeobachtungen bleiben erhalten. Ein neuer bestätigter Export kann einen unbestätigten/veralteten Snapshot auch bei identischem Inhalt ablösen. Live-Header-Nachweis weiterhin offen. |
| Blueposts: echte Erreichbarkeit, Staff-Filter, Hotfix-Zuordnung | Offline-Test bestanden; öffentlicher Transport- und fachlicher Test ausstehend; Modulschalter aus. |
| KI: tatsächlicher Provider/Modell, Kostenlimits, synthetische Schemaantwort, Staging-Signale/Events | Nur optional; keine echte kostenpflichtige Ausführung. Vorbereitung ergänzt zum atomaren Tages-Call-Cap einen produktiven Request-Payload-Cap von 128 KiB und angeforderten Completion-Cap von 4096 Tokens (Anbieterparameter). Das ist kein finanzieller Cap; konkrete Modellkompatibilität, Tokenzählung, Anbieter-Projektbudget und Ausgabenfreigabe bleiben vor KI-Freigabe erforderlich. AH kann ohne KI bleiben. |
| Historienimport | Implementiert, optional, separat in einer wegwerfbaren Restore-Kopie proben. Nicht Teil der Transportprüfung. Keine Datenübernahme als Freigabevoraussetzung erfinden. |
| Datenfrische-, Fehler-, Rollback-, Überwachungs- und Lastabnahme | Für Live-Freigabe im isolierten Staging nachweisen: 401/403/429/5xx/Timeout, keine Folgecalls nach Lease-/Config-Verlust, keine veralteten Empfehlungen oder API-Calls durch Reads; keine sensiblen Details in Logs/Dashboard; Rückfall auf deaktiviert ohne Datenverlust. Keine realen 429 absichtlich provozieren. |
| Explizite Betreiberfreigabe | Ausstehend. Die Freigabe ist ein eigener Arbeitsschritt, kein Flag der Probe. |

## Staging-Abnahme und Rückfallplanung

Offline-Suite: `python -m unittest discover -s tests -p 'test_ah_*.py'`; vollständige PostgreSQL-Suite im bestehenden `guildwatch_test`-System gemäß `tests/postgres_application.py`. Für einen späteren Live-End-to-End-Test eine neue isolierte Umgebung mit separaten Testcredentials, eigenem leeren PostgreSQL und fiktiven Gilden-/Mitgliedsdaten erstellen. Niemals `RUNTIME_READY` auf dem produktiven System oder im Merge-Branch umstellen. Die vorhandenen Fixture-Patches dürfen ausschließlich in isolierten Tests laufen; tatsächliche Provider und Live-DB nicht vermischen. Keine unautorisierte produktive Probe oder automatische Aktivierung. Pro Check den Commit, Zeitpunkt UTC, Umgebung, Quelle/Provider, ausschließlich redigierten Report, Ergebnis (bestanden/fehlgeschlagen/nicht geprüft), manuell bestätigten Marktbeleg und verbleibende Blocker in #229 dokumentieren.

Vor späterem Unlock eine separate Freigabe-PR mit Review der harten Sperre; keine Änderung an Rangmatrix-/Tracker-Sperren. Betrieb zunächst mit KI/News aus, falls diese nicht abgenommen sind; AH vollständig ausfallsicher abschalten. Nach einer späteren Freigabe im Fehlerfall AH deaktivieren (keine neuen Jobs; bereits gestartete Netzwerkcalls können nicht rückgängig gemacht werden), Diagnose/Lease-Auslauf kontrollieren, keine Daten löschen und bei Bedarf auf den geprüften Build zurückfallen. Keine Freigabe nur aufgrund grüner CI.

## Quellen

- [Community-Marktzuordnung](https://us.forums.blizzard.com/en/blizzard/t/wow-forever-auction-api-what-do-the-5-sets-of-auction-house/60822), [Community-API-Routen und Limitierungen](https://blizzard.pinta.land/forever/auctions/), am 19.12.2026 geprüft, keine offizielle Marktgarantie.
- [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create), [Google Gemini OpenAI-Kompatibilität](https://ai.google.dev/gemini-api/docs/openai), [NVIDIA NIM LLM-APIs](https://docs.api.nvidia.com/nim/reference/llm-apis). Modellparameter müssen mit dem konkret gewählten Testmodell geprüft werden.

### Follow-up: Medien-URL und Icon-Fallback

Der Live-Bericht vom 19.12.2026 bestätigte DE/EN-Namen und Tooltip für Item
13444, aber keine validierte Blizzard-Medien-URL. Die ursprüngliche Ausgabe
unterscheidet 404, fehlendes Icon und abgelehnte URL nicht; die konkrete
Upstream-Ursache ist daher noch nicht nachgewiesen.

Der AH-Parser und der signierte lokale Bildproxy verwenden nun dieselbe
strikte Icon-Validierung, einschließlich der bereits vom Proxy unterstützten
Forever-Pfade auf dem bestehenden Render-CDN. Keine zusätzlichen CDN-Hosts,
Redirects, Query-Parameter oder beliebigen Dateipfade zulassen. Der
ID-verifizierte Katalog-Icon bleibt primär; der signierte Bildproxy versucht
bei Bedarf die validierte Blizzard-Alternative und die bereits vorhandenen
Namens-CDN-Alternativen, bevor ein lokales Ersatzsymbol erscheint.
Keine zusätzlichen Provider-Requests beim Live-Transporttest.

Der redigierte Blizzard-Bericht enthält zusätzlich `media_status`:
`validated`, `item_not_found`, `media_not_found`, `icon_missing` oder
`icon_rejected`; `pinned_icon_available` bestätigt nur die vorhandene
Katalogzuordnung (nicht die tatsächliche CDN-Erreichbarkeit). Roh-URLs,
Antwortdaten und Zugangsdaten werden weiterhin nicht ausgegeben.
Wiederhole nach technischer Integration die isolierte Blizzard-Probe am
neuen geprüften Commit. Kein Unlock bei fehlender/verweigerter Media-Antwort;
CDN-Erreichbarkeit und visuelle Darstellung in isoliertem Staging prüfen.

### Controlled activation preflight (locked)

The admin AH settings display a read-only review of the **saved** configuration,
current approved site guild, supported market, module switch, Blizzard credential
syntax/presence and external-worker mode. No provider, database mutation or
authorization is performed by this review. `RUNTIME_READY=False` remains unchanged;
no token is issued while locked, and even a crafted activation POST returns 409.
Core worker health, actual target deployment and fresh market data still require
operator verification; this preflight is not a live health/market probe.

A separately authorized future release must keep the default disabled and require
an explicit platform-admin confirmation. The prepared server path binds the
review to the exact saved revision, guild, realm/market, credential configuration,
session and a ten-minute expiry. Save any changes while disabled and reload
before review; activation cannot be combined with settings changes. Initial
activation requires provider none, empty model/key and news disabled. Optional
KI/News need a separate release. The receipt is written atomically with the new
revision, and both worker and cached HTTP scope reject a legacy enabled flag
without a matching receipt. A receipt detects stale or inconsistent configuration,
not an attacker with arbitrary DB write access. Deactivation deletes the receipt;
no history is deleted. After switching credentials or target, disable, save and
review again. A guild module switch blocks access/jobs while off.

The settings/diagnostic notices reflect actual runtime and receipt state.
The locked production code path remains unchanged; only synthetic tests patch
readiness and create fixture receipts when testing feature parity. No real
activation, deployment, external API or paid calls in this change.
