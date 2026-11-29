"""Song profiles: what GMV keeps about one playback of a song, and what a person changes.

``model`` has the data (a compact timeline of detected energy, the sections a person drew
and the rule that blends the two) and knows nothing about players or windows. ``manager``
turns what the media-session monitor reports into playback occurrences and is the one
place the visual state asks for the effective energy. Nothing here reads or keeps audio,
and nothing reaches an analyzer: a profile only moves the broad visual energy.
"""
