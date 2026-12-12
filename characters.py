CLASSES={"WARRIOR","PALADIN","HUNTER","ROGUE","PRIEST","SHAMAN","MAGE","WARLOCK","DRUID"}
ROLES={"T":"Tank","H":"Heiler","D":"DD","M":"Melee","R":"Ranged"}
RAID_ROLES={"T":"Tank","M":"Melee","R":"Ranged","H":"Heiler"}
ROLE_EMOJI_IDS={"H":898011741735235645,"T":878310168289505301,"R":592446395596931072,"M":734439523328720913}

def web_raid_groups(event):
    """Use only the already visibility-filtered participant fields."""
    groups={key:[] for key in ("T","M","R","H","D","5","9","8","2","other")}
    players=event.get("participants",[])
    roles_visible=event.get("rolesVisible",False)
    for player in players:
        status=player.get("status")
        role=player.get("role","")
        if status in (5,9,8,2):
            key=str(status)
        elif status is not None and status not in (1,3,6):
            key="other"
        elif roles_visible and role in RAID_ROLES:
            key=role
        elif roles_visible and role=="D":
            key="D"
        else:
            key="other"
        groups[key].append(player)
    labels={**RAID_ROLES,"D":"DPS (nicht zugeordnet)","5":"Ersatzbank","9":"Verspätet","8":"Unsicher","2":"Abwesend","other":"Weitere Teilnehmer"}
    limits=event.get("roleLimits",{})
    return [(key,labels[key],sorted(groups[key],key=lambda p:p["name"].casefold()),limits.get(key,0) if key in RAID_ROLES else 0)
            for key in groups if groups[key] or (roles_visible and key in RAID_ROLES)]

# Player-declared Classic talent trees; not a live talent validation.
_SPEC_ROWS=[
("warrior_arms","WARRIOR","Waffen","M","ability_warrior_savageblow"),
("warrior_fury","WARRIOR","Furor","M","ability_warrior_innerrage"),
("warrior_protection","WARRIOR","Schutz","T","inv_shield_06"),
("paladin_holy","PALADIN","Heilig","H","spell_holy_holybolt"),
("paladin_protection","PALADIN","Schutz","TM","spell_holy_devotionaura"),
("paladin_retribution","PALADIN","Vergeltung","M","spell_holy_auraoflight"),
("hunter_beast","HUNTER","Tierherrschaft","R","ability_hunter_beasttaming"),
("hunter_marks","HUNTER","Treffsicherheit","R","ability_marksmanship"),
("hunter_survival","HUNTER","Überleben","RM","ability_hunter_swiftstrike"),
("rogue_assassination","ROGUE","Meucheln","M","ability_rogue_eviscerate"),
("rogue_combat","ROGUE","Kampf","M","ability_backstab"),
("rogue_subtlety","ROGUE","Täuschung","M","ability_stealth"),
("priest_discipline","PRIEST","Disziplin","H","spell_holy_powerwordshield"),
("priest_holy","PRIEST","Heilig","H","spell_holy_guardianspirit"),
("priest_shadow","PRIEST","Schatten","R","spell_shadow_shadowwordpain"),
("shaman_elemental","SHAMAN","Elementar","R","spell_nature_lightning"),
("shaman_enhancement","SHAMAN","Verstärkung","MT","spell_nature_lightningshield"),
("shaman_restoration","SHAMAN","Wiederherstellung","H","spell_nature_magicimmunity"),
("mage_arcane","MAGE","Arkan","R","spell_holy_magicalsentry"),
("mage_fire","MAGE","Feuer","R","spell_fire_firebolt02"),
("mage_frost","MAGE","Frost","R","spell_frost_frostbolt02"),
("warlock_affliction","WARLOCK","Gebrechen","R","spell_shadow_deathcoil"),
("warlock_demonology","WARLOCK","Dämonologie","RT","spell_shadow_metamorphosis"),
("warlock_destruction","WARLOCK","Zerstörung","R","spell_shadow_rainoffire"),
("druid_balance","DRUID","Gleichgewicht (Eule)","R","spell_nature_starfall"),
("druid_feral","DRUID","Wilder Kampf","TM","ability_racial_bearform"),
("druid_restoration","DRUID","Wiederherstellung","H","spell_nature_healingtouch")]
SPECS={key:dict(class_token=cls,label=label,roles=roles,icon=icon) for key,cls,label,roles,icon in _SPEC_ROWS}
# Keep old keys readable; new choices always resolve to exactly one raid role.
_SPEC_VARIANTS={
    "druid_feral":(("T","Bär","ability_racial_bearform"),("M","Katze","ability_druid_catform")),
    "paladin_protection":(("T","Schutz (Tank)",None),("M","Schutz (Melee)",None)),
    "hunter_survival":(("R","Überleben (Ranged)",None),("M","Überleben (Melee)",None)),
    "shaman_enhancement":(("M","Verstärkung (Melee)",None),("T","Verstärkung (Tank)",None)),
    "warlock_demonology":(("R","Dämonologie (Ranged)",None),("T","Dämonologie (Tank)",None)),
}
for original,variants in _SPEC_VARIANTS.items():
    for role,label,icon in variants:
        SPECS[original+"_"+role.lower()]=dict(SPECS[original],label=label,roles=role,icon=icon or SPECS[original]["icon"])
SELECTABLE_SPECS={key:spec for key,spec in SPECS.items() if key not in _SPEC_VARIANTS}
SPEC_ICONS={key:spec["icon"] for key,spec in SELECTABLE_SPECS.items()}
def canonical_spec(key,role=None):
    if key in _SPEC_VARIANTS:
        candidate=key+"_"+str(role or "").lower()
        return candidate if candidate in SELECTABLE_SPECS else ""
    return key if key in SELECTABLE_SPECS else ""
TREE_NAMES={
"WARRIOR":[("warrior_arms","Waffen","Arms"),("warrior_fury","Furor","Fury"),("warrior_protection","Schutz","Protection")],
"PALADIN":[("paladin_holy","Heilig","Holy"),("paladin_protection","Schutz","Protection"),("paladin_retribution","Vergeltung","Retribution")],
"HUNTER":[("hunter_beast","Tierherrschaft","Beast Mastery"),("hunter_marks","Treffsicherheit","Marksmanship"),("hunter_survival","Überleben","Survival")],
"ROGUE":[("rogue_assassination","Meucheln","Assassination"),("rogue_combat","Kampf","Combat"),("rogue_subtlety","Täuschung","Subtlety")],
"PRIEST":[("priest_discipline","Disziplin","Discipline"),("priest_holy","Heilig","Holy"),("priest_shadow","Schatten","Shadow")],
"SHAMAN":[("shaman_elemental","Elementarkampf","Elemental Combat"),("shaman_enhancement","Verstärkung","Enhancement"),("shaman_restoration","Wiederherstellung","Restoration")],
"MAGE":[("mage_arcane","Arkan","Arcane"),("mage_fire","Feuer","Fire"),("mage_frost","Frost","Frost")],
"WARLOCK":[("warlock_affliction","Gebrechen","Affliction"),("warlock_demonology","Dämonologie","Demonology"),("warlock_destruction","Zerstörung","Destruction")],
"DRUID":[("druid_balance","Gleichgewicht","Balance"),("druid_feral","Wilder Kampf","Feral Combat"),("druid_restoration","Wiederherstellung","Restoration")]}
CLASS_IDS=dict(WARRIOR=1,PALADIN=2,HUNTER=3,ROGUE=4,PRIEST=5,SHAMAN=7,MAGE=8,WARLOCK=9,DRUID=11)
def spec_tree(key):
    for entries in TREE_NAMES.values():
        for tree,_,_ in entries:
            if key==tree or key in (tree+"_t",tree+"_m",tree+"_r",tree+"_h"):return tree
    return ""
def named_tree(token,name):
    name=str(name).strip().casefold()
    aliases={"elementar":"shaman_elemental","elemental":"shaman_elemental","wildheit":"druid_feral","feral":"druid_feral","gleichgewicht (eule)":"druid_balance","resto":"shaman_restoration"}
    for key,de,en in TREE_NAMES.get(token,[]):
        if name in (de.casefold(),en.casefold()) or aliases.get(name)==key:return key
    return ""
def spec_options(token,role=None):
    return [(key,s) for key,s in SELECTABLE_SPECS.items() if s["class_token"]==token and (role is None or role==s["roles"])]


def group_characters(characters):
    by_name={p["name"].casefold():p for p in characters}
    def root(p):
        current=p
        visited={p["name"].casefold()}
        while current.get("main"):
            key=current["main"].casefold()
            if key in visited or key not in by_name:
                return p["name"].casefold()
            visited.add(key)
            current=by_name[key]
        return current["name"].casefold()
    groups={}
    for p in characters:
        key=root(p)
        group=groups.setdefault(key,{"main":by_name[key],"twinks":[]})
        if p["name"].casefold()!=key:group["twinks"].append(p)
    for group in groups.values():
        group["twinks"].sort(key=lambda p:p["name"].casefold())
    return sorted(groups.values(),key=lambda g:g["main"]["name"].casefold())

def role_labels(value):
    return [label for code,label in ROLES.items() if code in (value or "")]


def raid_role_groups(event):
    """Group each visible participant exactly once; never infer a role from class."""
    groups={"T":[], "H":[], "D":[], "M":[], "R":[], "multi":[], "unknown":[]}
    for p in event.get("participants",[]):
        roles={code for code in (p.get("role") or "") if code in ROLES}
        key=next(iter(roles)) if len(roles)==1 else "multi" if roles else "unknown"
        groups[key].append(p)
    order={"T":"Tanks","M":"Melee","R":"Ranged","H":"Heiler","D":"DPS (nicht zugeordnet)","multi":"Mehrere Rollen","unknown":"Rolle unbekannt"}
    return [(key,order[key],sorted(groups[key],key=lambda p:p["name"].casefold())) for key in order if groups[key] or key in ("T","H","M","R")]
