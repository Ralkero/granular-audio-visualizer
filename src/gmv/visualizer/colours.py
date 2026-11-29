"""The colours of the energy states: effects, roles, themes. No Qt here.

Every colour the energy states draw with comes from one ``ColourConfig``: for each
customizable effect (``EFFECTS``) and each of its roles, five colours, one per energy state
(``energy.STATES``). A colour is ``#rrggbbaa``; the alpha is how strongly the effect shows
it, for the effects that have a strength of their own (``Effect.alpha``).

* **Themes.** A theme is one complete set: every effect, every role, all five states.
  Built-in themes (``BUILTIN``) are made here from five four-colour palettes and can never be
  changed, renamed or deleted. Custom themes are the user's.
* **Working colours.** What is drawn is the working set (``colours``), which starts as a
  copy of the applied theme and takes every edit at once. Saving writes it to a custom
  theme; applying a theme replaces it.
* **Automatic or customized.** With ``mode`` ``"automatic"`` the built-in default theme is
  drawn, whatever the working colours are; any edit or applied theme switches to
  ``"custom"``.
* **Resolving.** ``resolve`` gives the colours of one moment: the five states mixed in the
  shares the energy blend has (in steps, so each mix is worked out once and kept).

A theme changes colours only: nothing here is read by the energy states, the analysis or
the Sonic Character.
"""

from dataclasses import dataclass

from .energy import BLEND_STEPS, STATES

DEFAULT = "Default Energy"
RECENT, SWATCHES = 12, 24


@dataclass(frozen=True)
class Effect:
    key: str
    title: str
    what: str
    roles: tuple  # (role, title, slot of the state palette it starts from, default alpha)
    alpha: bool = False  # whether its colours carry a strength of their own


# A state palette has four slots: deep (the dark ground colour), main, bright, accent.
EFFECTS = (
    Effect("spectrum", "Main visualizer", "The spectrum: bars, spikes and their peaks.",
           (("primary", "Low end", "main", 255), ("secondary", "High end", "accent", 255),
            ("highlight", "Peaks and flashes", "bright", 255))),
    Effect("core", "Core and plasma", "The centre of the radial view, the plasma and the rings round it.",
           (("primary", "Body", "main", 255), ("secondary", "Depths", "deep", 255),
            ("glow", "Glow", "bright", 255))),
    Effect("vocals", "Vocal visualization", "The vocal layer, shown only while a voice is detected.",
           (("primary", "Strands", "bright", 255), ("glow", "Body of light", "main", 200)), True),
    Effect("lighting", "Global lighting and glow",
           "The colour atmosphere over the whole picture and the background glow.",
           (("primary", "Atmosphere", "deep", 150), ("secondary", "Background glow", "main", 255)), True),
    Effect("distortion", "Full-screen distortion", "The colour fringes where the picture is pulled apart.",
           (("primary", "Fringe, outward", "accent", 220), ("secondary", "Fringe, inward", "bright", 220)), True),
    Effect("shockwave", "Shockwaves and impacts", "The waves heavy hits send across the picture, and their flash.",
           (("primary", "Wave", "accent", 230), ("highlight", "Front and flash", "bright", 255)), True),
    Effect("particles", "Particles and highlights", "Sparks, streaks at attacks and small points of light.",
           (("primary", "Particles", "bright", 255), ("highlight", "Streaks", "accent", 255))),
)  # fmt: skip
BY_KEY = {effect.key: effect for effect in EFFECTS}
KEYS = tuple(f"{effect.key}.{role[0]}" for effect in EFFECTS for role in effect.roles)

# Built-in themes: for each state, (deep, main, bright, accent).
PALETTES = {
    DEFAULT: (
        ("#0b1e4d", "#1d4ed8", "#bfe3ff", "#5fd4e6"),  # midnight, deep blue, ice, subtle cyan
        ("#0d7f86", "#1e5fe0", "#22d3ee", "#2dd4bf"),  # teal, cobalt, brighter cyan, turquoise
        ("#4338ca", "#8b5cf6", "#22e0ff", "#2f6bff"),  # indigo, violet, cyan, electric blue
        ("#b012f0", "#ff2d95", "#00f0ff", "#ff00d4"),  # electric purple, hot pink, cyan, magenta
        ("#7a1dff", "#ff10f0", "#ffffff", "#ff4d1a"),  # ultraviolet, neon magenta, white, orange-red
    ),
    "Blue Atmosphere": (
        ("#071a3d", "#17409e", "#a9d4f5", "#4aa8c9"),
        ("#0b3a70", "#1f66c9", "#7cc7f7", "#38b6d9"),
        ("#0f4fa3", "#2f86f0", "#9fe3ff", "#35d0e8"),
        ("#1b5fd0", "#4aa3ff", "#c9f1ff", "#5ff0ff"),
        ("#2a6cff", "#6fc3ff", "#ffffff", "#b8fbff"),
    ),
    "Redline": (
        ("#2a0a10", "#7a1626", "#f0b9a8", "#c9502e"),
        ("#4a0d16", "#a81e2c", "#ffb38a", "#e0642a"),
        ("#6d0f18", "#d42a2a", "#ffc46b", "#ff7a1f"),
        ("#8f0f1a", "#ff3b2f", "#ffe08a", "#ff9a1a"),
        ("#b00a1a", "#ff4b1f", "#ffffff", "#ffd21a"),
    ),
    "Ultraviolet": (
        ("#140a33", "#3b1a8f", "#c7b8ff", "#6d5ae6"),
        ("#1f0f52", "#5a26c9", "#b79cff", "#7c6cff"),
        ("#3311a0", "#7a2cff", "#d0a6ff", "#a04dff"),
        ("#5a0fd0", "#b026ff", "#f0b3ff", "#e04dff"),
        ("#7a00ff", "#d400ff", "#ffffff", "#ff5cf0"),
    ),
}
SLOTS = ("deep", "main", "bright", "accent")


def parse(colour):
    """(r, g, b, a) 0..255 of ``#rgb``, ``#rrggbb`` or ``#rrggbbaa`` (the ``#`` may be left
    out); None for anything else."""
    if not isinstance(colour, str):
        return None
    text = colour.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) == 6:
        text += "ff"
    if len(text) != 8:
        return None
    try:
        return tuple(int(text[index : index + 2], 16) for index in (0, 2, 4, 6))
    except ValueError:
        return None


def code(r, g, b, a=255):
    return "#" + "".join(f"{min(255, max(0, round(c))):02x}" for c in (r, g, b, a))


def normal(colour):
    """``colour`` as ``#rrggbbaa``, or None if it is not a colour."""
    parts = parse(colour)
    return code(*parts) if parts else None


def built(palettes):
    """A complete set of colours from five state palettes."""
    found = {}
    for effect in EFFECTS:
        for role, _title, slot, alpha in effect.roles:
            found[f"{effect.key}.{role}"] = [
                code(*parse(palette[SLOTS.index(slot)])[:3], alpha) for palette in palettes
            ]
    return found


BUILTIN = {name: built(palettes) for name, palettes in PALETTES.items()}


class Resolved:
    """The colours of one moment. ``rgb(effect, role)`` is ``#rrggbb``; ``alpha(...)`` 0..1.
    ``key`` is the same for the same colours, for renderers that keep pictures."""

    __slots__ = ("key", "_rgb", "_alpha")

    def __init__(self, key, colours):
        self.key = key
        self._rgb = {name: code(*value[:3])[:7] for name, value in colours.items()}
        self._alpha = {name: value[3] / 255.0 for name, value in colours.items()}

    def rgb(self, effect, role):
        return self._rgb[f"{effect}.{role}"]

    def alpha(self, effect, role):
        return self._alpha[f"{effect}.{role}"]

    def __eq__(self, other):
        return isinstance(other, Resolved) and other.key == self.key

    def __hash__(self):
        return hash(self.key)

    def __repr__(self):
        return f"Resolved{self.key}"


class ColourConfig:
    def __init__(self):
        self.custom = {}  # name -> colours, the user's themes, in the order made
        self.active = DEFAULT  # the theme the working colours came from
        self.colours = self._copy(BUILTIN[DEFAULT])
        self.mode = "automatic"
        self.recent, self.swatches = [], []
        self.version = 0  # goes up with every change that could alter a picture
        self._resolved = {}

    @staticmethod
    def _copy(colours):
        return {key: list(colours[key]) for key in KEYS}

    def _touch(self):
        self.version += 1
        self._resolved.clear()

    # -- themes -------------------------------------------------------------------------------

    def names(self):
        """Every theme, built-in first."""
        return list(BUILTIN) + list(self.custom)

    def builtin(self, name):
        return name in BUILTIN

    def theme(self, name):
        return BUILTIN.get(name) or self.custom.get(name)

    @property
    def modified(self):
        """Whether the working colours differ from the theme they came from."""
        theme = self.theme(self.active)
        return theme is None or any(self.colours[key] != theme[key] for key in KEYS)

    def valid_name(self, name):
        name = (name or "").strip()
        return name if name and len(name) <= 60 and name not in BUILTIN else None

    def apply(self, name):
        theme = self.theme(name)
        if theme is None:
            return False
        self.active, self.colours, self.mode = name, self._copy(theme), "custom"
        self._touch()
        return True

    def save_as(self, name):
        """The working colours as a custom theme of this name (new or replaced). A built-in
        name is refused."""
        name = self.valid_name(name)
        if name is None:
            return False
        self.custom[name] = self._copy(self.colours)
        self.active, self.mode = name, "custom"
        self._touch()
        return True

    def duplicate(self, name, new):
        theme, new = self.theme(name), self.valid_name(new)
        if theme is None or new is None or new in self.custom:
            return False
        self.custom[new] = self._copy(theme)
        self._touch()
        return True

    def rename(self, name, new):
        new = self.valid_name(new)
        if name not in self.custom or new is None or new in self.custom:
            return False
        self.custom = {(new if key == name else key): value for key, value in self.custom.items()}
        if self.active == name:
            self.active = new
        self._touch()
        return True

    def delete(self, name):
        if name not in self.custom:
            return False
        del self.custom[name]
        if self.active == name:  # the working colours stay; they no longer belong to a theme
            self.active = DEFAULT
        self._touch()
        return True

    def restore_defaults(self):
        """The built-in default again, drawn automatically. Custom themes are kept."""
        self.active, self.colours, self.mode = DEFAULT, self._copy(BUILTIN[DEFAULT]), "automatic"
        self._touch()

    def set_mode(self, mode):
        if mode in ("automatic", "custom") and mode != self.mode:
            self.mode = mode
            self._touch()

    # -- colours ------------------------------------------------------------------------------

    def get(self, effect, role, state):
        return self.colours[f"{effect}.{role}"][state]

    def set(self, effect, role, state, colour):
        """One colour of the working set. Returns it as stored, or None if refused."""
        key, colour = f"{effect}.{role}", normal(colour)
        if key not in self.colours or colour is None or not 0 <= state < len(STATES):
            return None
        if not BY_KEY[effect].alpha:
            colour = colour[:7] + "ff"
        if self.colours[key][state] != colour or self.mode != "custom":
            self.colours[key][state] = colour
            self.mode = "custom"
            self._touch()
        return colour

    def reset_effect(self, effect):
        """One effect back to the built-in default's colours, in all five states."""
        if effect not in BY_KEY:
            return False
        for role in BY_KEY[effect].roles:
            key = f"{effect}.{role[0]}"
            self.colours[key] = list(BUILTIN[DEFAULT][key])
        self._touch()
        return True

    def note_recent(self, colour):
        colour = normal(colour)
        if colour:
            self.recent = ([colour] + [c for c in self.recent if c != colour])[:RECENT]

    def add_swatch(self, colour):
        colour = normal(colour)
        if colour and colour not in self.swatches:
            self.swatches = (self.swatches + [colour])[-SWATCHES:]

    def remove_swatch(self, colour):
        self.swatches = [c for c in self.swatches if c != normal(colour)]

    def drawn(self):
        """The set that is drawn now."""
        return BUILTIN[DEFAULT] if self.mode == "automatic" else self.colours

    def resolve(self, steps, lift=0):
        """The colours for an energy blend given in ``BLEND_STEPS`` steps per state. ``lift``
        (-2..2) lightens or darkens them a little, for bright or dark sound."""
        key = (self.version, tuple(steps), lift)
        found = self._resolved.get(key)
        if found is None:
            if len(self._resolved) > 256:
                self._resolved.clear()
            colours, mixed = self.drawn(), {}
            for name in KEYS:
                parts = [parse(colour) for colour in colours[name]]
                value = [sum(part[c] * step for part, step in zip(parts, steps, strict=True)) / BLEND_STEPS
                         for c in range(4)]  # fmt: skip
                if lift > 0:
                    value[:3] = [c + (255 - c) * 0.09 * lift for c in value[:3]]
                elif lift < 0:
                    value[:3] = [c * (1 + 0.07 * lift) for c in value[:3]]
                mixed[name] = value
            found = self._resolved[key] = Resolved(key, mixed)
        return found

    # -- saving -------------------------------------------------------------------------------

    def to_dict(self):
        return {
            "version": 1,
            "mode": self.mode,
            "active": self.active,
            "colours": self._copy(self.colours),
            "themes": {name: self._copy(theme) for name, theme in self.custom.items()},
            "recent": list(self.recent),
            "swatches": list(self.swatches),
        }

    @staticmethod
    def _checked(colours, fallback):
        """A complete set from saved data: anything missing or unreadable is the fallback's."""
        found = {}
        for key in KEYS:
            saved = colours.get(key) if isinstance(colours, dict) else None
            row = []
            for state in range(len(STATES)):
                colour = normal(saved[state]) if isinstance(saved, list) and len(saved) == len(STATES) else None
                row.append(colour or fallback[key][state])
            found[key] = row
        return found

    def restore(self, saved):
        """Take what ``to_dict`` gave. Built-in themes are never taken from saved data."""
        if not isinstance(saved, dict):  # nothing saved yet, or unreadable: the default
            saved = {}
        default = BUILTIN[DEFAULT]
        themes = saved.get("themes")
        self.custom = {}
        if isinstance(themes, dict):
            for name, colours in themes.items():
                if self.valid_name(name) == name:
                    self.custom[name] = self._checked(colours, default)
        active = saved.get("active")
        self.active = active if self.theme(active) is not None else DEFAULT
        self.colours = self._checked(saved.get("colours"), self.theme(self.active))
        self.mode = "custom" if saved.get("mode") == "custom" else "automatic"
        recent, swatches = saved.get("recent"), saved.get("swatches")
        self.recent = [c for c in map(normal, recent if isinstance(recent, list) else []) if c][:RECENT]
        self.swatches = [c for c in map(normal, swatches if isinstance(swatches, list) else []) if c][:SWATCHES]
        self._touch()
