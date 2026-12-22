"""Shared, allowlisted portal palettes and WCAG contrast validation."""
import re
from functools import lru_cache

THEMES = {
    "classic": "Nachtblau & Gold",
    "forest": "Smaragd",
    "violet": "Amethyst",
    "slate": "Stahlblau",
    "ember": "Glut",
    "light": "Helles Pergament",
    "parchment": "Klassisches Pergament"
}
PALETTES = {
    "classic": {
        "scheme": "dark",
        "bg": "#0b1727",
        "panel": "#142942",
        "line": "#344c66",
        "gold": "#e6bb65",
        "text": "#e2e9f1",
        "muted": "#a5b7c9",
        "green": "#9ad5a1",
        "red": "#ffc0b8",
        "warning": "#f2bb59",
        "surface-raised": "#1b314a",
        "surface-hover": "#223b57",
        "surface-inset": "#102339",
        "control-bg": "#0b1b2e",
        "control-line": "#425c77",
        "border-strong": "#536e88",
        "topbar": "#0e233d",
        "hero-glow": "#263f59",
        "hero-start": "#0d2038",
        "hero-end": "#1e3650",
        "panel-end": "#11243b",
        "label-color": "#c5d3e2",
        "hero-text": "#b9c9d9",
        "accent-start": "#f5d17c",
        "accent-end": "#d5a64b",
        "accent-ink": "#101c2c",
        "accent-border": "#a77b32",
        "tank-color": "#a9ccf3",
        "damage-color": "#eab09b"
    },
    "forest": {
        "scheme": "dark",
        "bg": "#081e1b",
        "panel": "#10352e",
        "line": "#386459",
        "gold": "#8ce6bf",
        "text": "#e2e9f1",
        "muted": "#aecbc1",
        "green": "#9ad5a1",
        "red": "#ffc0b8",
        "warning": "#f2bb59",
        "surface-raised": "#17443b",
        "surface-hover": "#21554b",
        "surface-inset": "#0b2b25",
        "control-bg": "#0b2722",
        "control-line": "#46786d",
        "border-strong": "#57877a",
        "topbar": "#0d2f28",
        "hero-glow": "#205247",
        "hero-start": "#092620",
        "hero-end": "#17443b",
        "panel-end": "#0d2923",
        "label-color": "#c5e1d8",
        "hero-text": "#c4e0d7",
        "accent-start": "#8ce6bf",
        "accent-end": "#8ce6bf",
        "accent-ink": "#102a23",
        "accent-border": "#8ce6bf",
        "tank-color": "#a9ccf3",
        "damage-color": "#eab09b"
    },
    "violet": {
        "scheme": "dark",
        "bg": "#181428",
        "panel": "#292040",
        "line": "#51416f",
        "gold": "#d8b8ff",
        "text": "#e2e9f1",
        "muted": "#c0b5d6",
        "green": "#9ad5a1",
        "red": "#ffc0b8",
        "warning": "#f2bb59",
        "surface-raised": "#35294b",
        "surface-hover": "#42345d",
        "surface-inset": "#211a35",
        "control-bg": "#201a31",
        "control-line": "#695784",
        "border-strong": "#77649b",
        "topbar": "#201932",
        "hero-glow": "#3f3258",
        "hero-start": "#201832",
        "hero-end": "#392e50",
        "panel-end": "#211a34",
        "label-color": "#e1d7f0",
        "hero-text": "#d6c9e8",
        "accent-start": "#d8b8ff",
        "accent-end": "#d8b8ff",
        "accent-ink": "#1a1328",
        "accent-border": "#d8b8ff",
        "tank-color": "#a9ccf3",
        "damage-color": "#eab09b"
    },
    "slate": {
        "scheme": "dark",
        "bg": "#121a21",
        "panel": "#202c35",
        "line": "#485b68",
        "gold": "#a5ddf5",
        "text": "#e2e9f1",
        "muted": "#b2c5d0",
        "green": "#9ad5a1",
        "red": "#ffc0b8",
        "warning": "#f2bb59",
        "surface-raised": "#2a3943",
        "surface-hover": "#344752",
        "surface-inset": "#1b2730",
        "control-bg": "#17232b",
        "control-line": "#526d7c",
        "border-strong": "#627d8b",
        "topbar": "#1b2730",
        "hero-glow": "#344752",
        "hero-start": "#18262f",
        "hero-end": "#2a3943",
        "panel-end": "#1b2730",
        "label-color": "#d2e0e7",
        "hero-text": "#d2e0e7",
        "accent-start": "#a5ddf5",
        "accent-end": "#a5ddf5",
        "accent-ink": "#152631",
        "accent-border": "#a5ddf5",
        "tank-color": "#a9ccf3",
        "damage-color": "#eab09b"
    },
    "ember": {
        "scheme": "dark",
        "bg": "#221710",
        "panel": "#35261d",
        "line": "#705344",
        "gold": "#ffd0a1",
        "text": "#e2e9f1",
        "muted": "#dfc7b2",
        "green": "#9ad5a1",
        "red": "#ffc0b8",
        "warning": "#f2bb59",
        "surface-raised": "#453125",
        "surface-hover": "#553c2e",
        "surface-inset": "#2e2018",
        "control-bg": "#281b14",
        "control-line": "#89644d",
        "border-strong": "#9d755b",
        "topbar": "#302219",
        "hero-glow": "#553c2e",
        "hero-start": "#2c1e15",
        "hero-end": "#453125",
        "panel-end": "#2e2018",
        "label-color": "#f0dfcc",
        "hero-text": "#eddbcb",
        "accent-start": "#ffd0a1",
        "accent-end": "#ffd0a1",
        "accent-ink": "#2e1b0e",
        "accent-border": "#ffd0a1",
        "tank-color": "#a9ccf3",
        "damage-color": "#eab09b"
    },
    "light": {
        "scheme": "light",
        "bg": "#f4f6f9",
        "panel": "#ffffff",
        "line": "#9eacbd",
        "gold": "#69430a",
        "text": "#172436",
        "muted": "#435568",
        "green": "#236237",
        "red": "#9d2629",
        "warning": "#79500b",
        "surface-raised": "#e8edf4",
        "surface-hover": "#e1e8f0",
        "surface-inset": "#edf1f6",
        "control-bg": "#ffffff",
        "control-line": "#75869a",
        "border-strong": "#71849a",
        "topbar": "#ffffff",
        "hero-glow": "#e0e7f0",
        "hero-start": "#ffffff",
        "hero-end": "#e8edf4",
        "panel-end": "#f7f9fc",
        "label-color": "#33475a",
        "hero-text": "#435568",
        "accent-start": "#69430a",
        "accent-end": "#69430a",
        "accent-ink": "#ffffff",
        "accent-border": "#69430a",
        "tank-color": "#22548a",
        "damage-color": "#9a3e22"
    },
    "parchment": {
        "scheme": "light",
        "bg": "#efe0c1",
        "panel": "#fff3d8",
        "line": "#95784f",
        "gold": "#654115",
        "text": "#302315",
        "muted": "#55432a",
        "green": "#22532d",
        "red": "#852c26",
        "warning": "#70410a",
        "surface-raised": "#f5e5c4",
        "surface-hover": "#ebd7af",
        "surface-inset": "#f0dfb8",
        "control-bg": "#fff7e4",
        "control-line": "#91724b",
        "border-strong": "#806039",
        "topbar": "#f5e4bd",
        "hero-glow": "#ead3a6",
        "hero-start": "#fff1d2",
        "hero-end": "#eddbb6",
        "panel-end": "#f8e9ca",
        "label-color": "#4d371e",
        "hero-text": "#55432a",
        "accent-start": "#654115",
        "accent-end": "#654115",
        "accent-ink": "#fff7e4",
        "accent-border": "#654115",
        "tank-color": "#224b70",
        "damage-color": "#87371e"
    }
}
SURFACES = ("bg", "panel", "surface-raised", "surface-hover", "surface-inset", "control-bg",
            "topbar", "hero-glow", "hero-start", "hero-end", "panel-end")

def luminance(color):
    values = [int(color[i:i+2],16)/255 for i in (1,3,5)]
    values = [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
    return sum(v*w for v,w in zip(values,(.2126,.7152,.0722)))

def contrast(a,b):
    x,y=sorted((luminance(a),luminance(b)))
    return (y+.05)/(x+.05)

def validate_accent(theme, accent):
    if theme not in PALETTES or not isinstance(accent,str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",accent):
        return False
    return all(contrast(accent,PALETTES[theme][key])>=4.5 for key in SURFACES)

def palette(theme,accent=""):
    theme=theme if theme in PALETTES else "classic"
    result=dict(PALETTES[theme])
    if validate_accent(theme,accent):
        accent=accent.lower()
        ink=max(("#111111","#ffffff"),key=lambda color:contrast(accent,color))
        # Black/white endpoints guarantee readable button text.
        if contrast(accent,ink)<4.5:ink="#000000"
        result.update({"gold":accent,"accent-start":accent,"accent-end":accent,
                       "accent-border":accent,"accent-ink":ink})
    return result

def css_variables(theme,accent=""):
    return ";".join("--"+key+":"+value for key,value in palette(theme,accent).items())

@lru_cache(maxsize=256)
def accessible_class_color(theme, color):
    """Preserve the class hue when readable; adjust luminance, not accent identity."""
    theme=theme if theme in PALETTES else "classic"
    p=PALETTES[theme]
    if not isinstance(color,str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",color):return p["muted"]
    if all(contrast(color,p[s])>=4.5 for s in SURFACES):return color
    original=[int(color[i:i+2],16) for i in (1,3,5)]
    target=0 if p["scheme"]=="light" else 255
    for step in range(1,21):
        candidate="#"+"".join(f"{round(v+(target-v)*step/20):02x}" for v in original)
        if all(contrast(candidate,p[s])>=4.5 for s in SURFACES):return candidate
    return p["text"]
