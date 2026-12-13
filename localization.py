"""Independent account UI and WoW-data preferences."""
import json
from pathlib import Path
from flask import g, has_request_context

LANGUAGES = {"de": "de_DE", "en": "en_US"}
UI_EN = json.loads(Path(__file__).with_name("translations.json").read_text(encoding="utf-8"))
WOW_EN = {"Krieger":"Warrior","Paladin":"Paladin","Jäger":"Hunter","Schurke":"Rogue","Priester":"Priest","Schamane":"Shaman","Magier":"Mage","Hexenmeister":"Warlock","Druide":"Druid","Erste Hilfe":"First Aid","Schmiedekunst":"Blacksmithing","Lederverarbeitung":"Leatherworking","Alchimie":"Alchemy","Kräuterkunde":"Herbalism","Kochkunst":"Cooking","Bergbau":"Mining","Schneiderei":"Tailoring","Ingenieurskunst":"Engineering","Verzauberkunst":"Enchanting","Angeln":"Fishing","Kürschnerei":"Skinning","Lebenspunkte":"Health","Ressource":"Power","Stärke":"Strength","Beweglichkeit":"Agility","Intelligenz":"Intellect","Ausdauer":"Stamina","Willenskraft":"Spirit","Zauberheilung":"Spell healing","Zauberschaden":"Spell power","Rüstung":"Armor","Verteidigung":"Defense","Angriffskraft":"Attack power","Manaregeneration":"Mana regeneration","Manaregeneration im Kampf":"Mana regeneration in combat","Zauberkritisch":"Spell crit","Nahkampfkritisch":"Melee crit","Fernkampfkritisch":"Ranged crit","Zaubertreffer":"Spell hit","Nahkampftreffer":"Melee hit","Fernkampftreffer":"Ranged hit","Feuerwiderstand":"Fire resistance","Naturwiderstand":"Nature resistance","Frostwiderstand":"Frost resistance","Schattenwiderstand":"Shadow resistance","Arkanwiderstand":"Arcane resistance","Ressourcentyp":"Power type","Ehrenhafte Siege":"Honorable kills","Ehre":"Honor","Ehrenstufe":"Honor level","PvP-Rang":"PvP rank"}
SCHEMA = """CREATE TABLE IF NOT EXISTS user_languages (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    ui_language TEXT NOT NULL DEFAULT 'de' CHECK(ui_language IN ('de','en')),
    wow_language TEXT NOT NULL DEFAULT 'de' CHECK(wow_language IN ('de','en'))
);"""

def ui_language():
    return getattr(g,"ui_language","de") if has_request_context() else "de"

def data_language():
    return getattr(g,"wow_language","de") if has_request_context() else "de"

def ui(value, language=None):
    """German source keys with deterministic fallback; language can be explicit outside Flask."""
    return UI_EN.get(value,value) if (language or ui_language())=="en" and isinstance(value,str) else value

def format_number(value):
    if type(value) not in (int,float):
        return value
    formatted = format(value,",")
    return formatted.translate(str.maketrans(",.",".,")) if ui_language()=="de" else formatted

def wow(value):
    return WOW_EN.get(value,value) if data_language()=="en" and isinstance(value,str) else value

def region_locale(region):
    return "de_DE" if region=="eu" else "en_US"

def wow_locale(region,language=None):
    if language is None and has_request_context():language=getattr(g,"wow_language",None)
    return LANGUAGES.get(language,region_locale(region))

def locale_key(key,region,locale):
    return key if locale==region_locale(region) else key+":"+locale

def item_catalog_row(item):
    result=dict(item)
    if data_language()=="en" and result.get("english"):result["name"]=result["english"]
    return result
