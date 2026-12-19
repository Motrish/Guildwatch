"""German display labels; persisted internal identifiers remain stable."""
import re

TASK_NAMES={"capture":"Auktionshaus-Abruf","market_ai":"KI-Marktanalyse","news":"Bluepost-Abruf",
            "event_classification":"KI-Bluepost-Klassifizierung","event_checks":"Ereignisanalysen",
            "item_ai":"KI-Itemanalysen","item_names":"Deutsche Itemnamen","item_visuals":"Item-Icons & Tooltips","ai_probe":"KI-Verbindungstest"}
EVENT_TYPES={"raid":"Raid","drop_rate":"Dropchance","recipe":"Rezeptänderung","class_balance":"Klassenbalance",
             "consumable":"Verbrauchsgut","content":"Content-Update","other":"Sonstiges"}
STAGES={"announcement_before":"Vor Ankündigung","announcement_1h":"1 Std. nach Ankündigung",
        "announcement_6h":"6 Std. nach Ankündigung","announcement_24h":"24 Std. nach Ankündigung",
        "effective_before":"Vor Inkrafttreten","effective_1h":"1 Std. nach Inkrafttreten","effective_6h":"6 Std. nach Inkrafttreten",
        "effective_24h":"24 Std. nach Inkrafttreten","effective_72h":"72 Std. nach Inkrafttreten","effective_7d":"7 Tage nach Inkrafttreten"}
DIRECTIONS={"up":"Steigend","down":"Fallend","flat":"Stabil","unknown":"Unbekannt"}
PROVIDERS={"none":"Keiner","nvidia":"NVIDIA","google":"Google Gemini","openai":"OpenAI"}
FACTIONS={"alliance":"Allianz","horde":"Horde","blackwater":"Schwarzmeer"}
DETAILS={"AI disabled":"KI deaktiviert","Completed":"Abgeschlossen",
         "Waiting for market data":"Warte auf Marktdaten","Stored validated market analysis":"KI-Marktanalyse gespeichert",
         "Current snapshot already interpreted":"Aktueller Snapshot bereits analysiert",
         "Market data stale":"Marktdaten veraltet","Market data stale; no new recommendations":"Marktdaten veraltet; keine neuen Empfehlungen",
         "No new market observation (unchanged or older source)":"Keine neue Marktbeobachtung (unveränderte oder ältere Quelle)",
         "News disabled":"Bluepost-Abruf deaktiviert","AI disabled or model/key missing":"KI deaktiviert oder Modell/API-Key fehlt",
         "Daily AI call budget reached":"Tägliches KI-Aufruflimit erreicht","Invalid AI JSON response":"Ungültige JSON-Antwort der KI",
         "Blizzard credentials not configured":"Blizzard-Zugangsdaten fehlen"}

def task_detail(detail):
    if detail in DETAILS:
        return DETAILS[detail]
    match=re.fullmatch(r"New snapshot (\d+)",detail)
    if match:
        return f"Neuer Snapshot {match[1]}"
    match=re.fullmatch(r"Processed (\d+) item requests",detail)
    if match:
        return f"{match[1]} Item-Anfragen verarbeitet"
    if detail.startswith("Stored ") and " new revisions" in detail:
        return detail.replace("Stored ","").replace(" new revisions"," neue Revisionen gespeichert").replace(" observed"," beobachtet").replace(" new"," neu").replace("partial source failure","Teilfehler").replace("forum_posts","Forum").replace("hotfix_post","Hotfix-Artikel")
    return detail

def display_task(row,ai_enabled):
    detail=task_detail(row["detail"])
    disabled=(row["name"] in {"market_ai","item_ai","event_classification"} and not ai_enabled) or row["detail"]=="News disabled"
    if row["name"] in {"market_ai","item_ai"} and ("KI deaktiviert" in detail or row["detail"]=="AI disabled"):
        disabled=True
    return {**row,"label":TASK_NAMES.get(row["name"],row["name"]),"detail":detail,
            "display_status":"Deaktiviert" if disabled else "OK" if row["status"]=="ok" else "Fehler",
            "display_class":"insufficient" if disabled else "normal" if row["status"]=="ok" else "wait"}
