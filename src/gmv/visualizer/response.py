"""How strongly the picture answers the music: one place for every presentation gain.

A ``Response`` only says how large, bright and far things are drawn. It never reaches an
analyzer, a model, a threshold, a timestamp or the list of events: the same recording
gives the same attacks, pulses, pitches and presence judgements whatever the response is.
Renderers read it from the canvas (``Canvas.response``, handed to layers as
``stage.response``); they do not keep gains of their own.

``BASELINE`` is all ones and reproduces the picture as it was before this existed.
``EXPRESSIVE`` is the "Expressive Mode" of the settings: the same events, drawn larger and
brighter. Every value is a bounded multiplier (or an exponent below one, for curves that
must stay within 0..1), and every renderer clips what it draws to its own region, so no
response can push a shape out of its ring or a level past full.

Timing is not part of a response on purpose: how fast things swing, how long an impact
lasts and when it starts stay with the audio clock. The one exception is ``drift``, which
the character response integrates over audio time itself, so that ambient motion can run
faster for fast music without any jump; events keep their own times.

The character of the music reaches every renderer through the same object:
``visualizer.character.CharacterResponse.respond`` returns a response with these gains
scaled and the character's fields set. Given the energy states as well, it also sets the
last fields: what the whole picture does (displacement, waves, colour separation, a colour
atmosphere) and the colours of the present energy state.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Response:
    name: str = "baseline"
    # Instrument layers
    motion: float = 1.0  # displacement of strings, strands and the bass ring; reach of impacts
    impact: float = 1.0  # extra size and thickness at an attack, pulse or hit
    shine: float = 1.0  # brightness and opacity of instrument shapes and their flashes
    # Whole-mix spectrum
    spectrum_curve: float = 1.0  # exponent on bar heights (0..1): below one lifts them
    flash: float = 1.0  # how strongly an onset whitens the bars
    breath: float = 1.0  # how far the radial core swells with the level and the beat
    heat: float = 1.0  # how far the intensity colouring goes for the same intensity
    # Background
    glow: float = 1.0  # strength of the background glow and of the beat glow
    # Effects drawn by the graphics card (Radiant)
    plasma: float = 1.0  # density and light of the plasma, the energy rings and the filaments
    bloom: float = 1.0  # how far bright things light their surroundings
    # The character of the music (``visualizer.character``); at these defaults nothing of it
    # is drawn. Only ``CharacterResponse.respond`` sets them.
    turbulence: float = 0.0  # 0..1: how far shapes are distorted (rough, noisy sound)
    drift: float = 0.0  # extra seconds the ambient motion has run (pace); added to audio time
    tone: str | None = None  # the character's colour direction, ``#rrggbb``
    tone_mix: float = 0.0  # 0..1: how far colours are taken towards ``tone``
    voice: str | None = None  # the colour of the vocal layer
    character: float = 0.0  # 0..2: how strongly the character is applied at all
    # The energy state of the music (``visualizer.energy``) and what it does to the whole
    # picture. At these defaults nothing of it is drawn. Only ``respond`` sets them.
    energy: float = 0.0  # 0..1: the fast reading of the music's energy
    state: int = 0  # the energy state, 0 (calm) .. 4 (explosive)
    warp: float = 0.0  # 0..1: fluid displacement of the whole picture
    order: float = 0.5  # 0 (turbulent) .. 1 (precise): the kind of displacement (regularity)
    shock: float = 0.0  # 0..1: how strongly impacts send waves across the whole picture
    chroma: float = 0.0  # 0..1: how far colours are pulled apart
    atmosphere: float = 0.0  # 0..1: strength of the colour atmosphere over the picture
    contrast: float = 0.0  # 0..1: how far light and dark are pushed apart
    colours: object = None  # the colours of this moment (``colours.Resolved``)

    def lifted(self, values):
        """Bar heights (an array or a number in 0..1) through the spectrum curve."""
        return values if self.spectrum_curve == 1.0 else values**self.spectrum_curve


BASELINE = Response()
EXPRESSIVE = Response(
    name="expressive",
    motion=1.5,
    impact=1.5,
    shine=1.35,
    spectrum_curve=0.78,
    flash=1.5,
    breath=1.8,
    heat=1.25,
    glow=1.7,
    plasma=1.35,
    bloom=1.5,
)
