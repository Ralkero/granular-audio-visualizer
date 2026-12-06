#version 330
#define POSITIONS_PASS
#include "waves.glsl"
#include "common.glsl"
// Where every pixel of the scene looks the picture up, while the character, the energy state
// or an onset's wave is moving it: worked out here once, and read by all six scene passes,
// instead of six times over. xy: with the onsets' waves (every pass but the smoke); zw:
// without them (the smoke, which answers beats only). Kept in 32-bit floats, so a pass reads
// exactly the numbers it would have worked out itself.

void main() {
    vec2 still = flowed();
    fragment = vec4(waved(still), still);
}
