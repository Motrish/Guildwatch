CLASSES={"WARRIOR","PALADIN","HUNTER","ROGUE","PRIEST","SHAMAN","MAGE","WARLOCK","DRUID"}
ROLES={"T":"Tank","H":"Heiler","D":"DD"}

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
    groups={"T":[], "H":[], "D":[], "multi":[], "unknown":[]}
    for p in event.get("participants",[]):
        roles={code for code in (p.get("role") or "") if code in ROLES}
        key=next(iter(roles)) if len(roles)==1 else "multi" if roles else "unknown"
        groups[key].append(p)
    order={"T":"Tanks","H":"Heiler","D":"DPS","multi":"Mehrere Rollen","unknown":"Rolle unbekannt"}
    return [(key,order[key],sorted(groups[key],key=lambda p:p["name"].casefold())) for key in order if groups[key] or key in ("T","H","D")]
