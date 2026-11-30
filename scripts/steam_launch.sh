#!/bin/sh
# Start this checkout's Granular Music Visualizer from Steam: the program a Steam library
# entry (Add a Non-Steam Game) points at, for trying a branch in Gaming Mode without touching
# an installed GMV. It runs the checkout's own environment (.venv, made with
# `uv sync --locked --extra dev`).
#
# Steam can start its shortcuts with the library path of its own runtime, whose older
# libraries are not the ones GMV and the system expect; the path from before Steam is put
# back, as the installed launcher does. Started without a terminal, what the program says
# goes to steam-launch.log in the user's cache folder (replaced at each start).
here=$(dirname "$(readlink -f "$0")")
program="$here/../.venv/bin/gmv-visualizer"
log="${XDG_CACHE_HOME:-$HOME/.cache}/gmv-steam-launch.log"

case ${LD_LIBRARY_PATH-} in
  *steam-runtime* | *ubuntu12_32* | *ubuntu12_64*)
    LD_LIBRARY_PATH=${SYSTEM_LD_LIBRARY_PATH-}
    if [ -n "$LD_LIBRARY_PATH" ]; then export LD_LIBRARY_PATH; else unset LD_LIBRARY_PATH; fi
    ;;
esac

if [ -t 2 ]; then
  exec "$program" "$@"
fi
mkdir -p "$(dirname "$log")"
{
  echo "GMV (checkout $here/..) started $(date '+%Y-%m-%d %H:%M:%S')"
  for name in XDG_SESSION_TYPE XDG_CURRENT_DESKTOP WAYLAND_DISPLAY DISPLAY GAMESCOPE_WAYLAND_DISPLAY \
    SteamGameId SteamDeck QT_QPA_PLATFORM SDL_GAMECONTROLLER_ALLOW_STEAM_VIRTUAL_GAMEPAD \
    SDL_GAMECONTROLLER_IGNORE_DEVICES; do
    printf '%s=%s\n' "$name" "$(printenv "$name" || echo '(not set)')"
  done
  echo "--- what the program said"
} >"$log"
exec "$program" "$@" >>"$log" 2>&1
