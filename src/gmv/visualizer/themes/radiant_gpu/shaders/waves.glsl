// The waves of onsets, for the scene passes that are moved by them. Included before
// common.glsl, whose position() then passes every point through waved().
//
// Every onset still ringing is a front leaving the centre at WAVE_SPEED reaches a second
// (at the corners of a wide view in about 0.6 s) that pulls the picture out as it passes.
// u_shock (0..1, the energy state) is how hard; at 0 nothing is moved.
#define ONSET_WAVES
uniform float u_shock;
uniform int u_onset_count;
uniform vec3 u_onsets[8];  // age (s), strength, seed
const float WAVE_SPEED = 2.6;

vec2 waved(vec2 p) {
    if (u_shock <= 0.001) return p;
    float r = length(p);
    if (r < 1e-4) return p;
    float push = 0.0;
    for (int i = 0; i < u_onset_count; i++) {
        float age = u_onsets[i].x;
        float width = 0.10 + 0.22 * age;
        float d = (r - 0.12 - age * WAVE_SPEED) / width;
        push += u_onsets[i].y * exp(-d * d) * exp(-age * 3.2) * (-d);
    }
    return p - (p / r) * u_shock * 0.11 * push;
}
