// Shared by every scene pass: where a pixel is, the music, and the noise everything is
// made of.
//
// Positions are in units of the composition's reach (the radius of the radial view), with
// the centre at the origin and y downwards. Angles are clockwise from the top. All noise
// is a fixed function of its argument: the only things that change a picture are the
// uniforms, and the only clock is audio time.

in vec2 v_uv;
out vec4 fragment;

uniform vec2 u_size;      // the view, in logical pixels
uniform vec2 u_centre;    // centre of the composition, logical pixels, y down
uniform float u_reach;    // its radius, logical pixels
uniform float u_time;     // audio time, seconds (wrapped by the caller)
uniform float u_seed;

// Radii of the composition (radiant_gpu/scene.py), in units of the reach.
uniform float u_base, u_tips;        // the spectrum formation: its floor, its highest surface
uniform float u_contour, u_swing;    // the waveform
uniform float u_seg_low, u_seg_high; // the segments
uniform float u_frame, u_rim;        // the middle and the outer formation
uniform float u_zone;

// The music now, each 0..1.
uniform float u_level, u_intensity, u_flash, u_pulse, u_low, u_mid, u_high;
uniform float u_spectrum[48];  // the display spectrum, lows first
uniform float u_wave[48];      // envelope of the last seconds, newest first

// The response: how strongly things are drawn (never what happened).
uniform float u_plasma, u_motion, u_impact, u_shine;
// The character of the music: how far everything is distorted (rough, noisy sound), 0..1.
// At 0 the picture is exactly the undistorted one.
uniform float u_turbulence;
// The energy state: how far the whole picture flows (u_warp), and whether as a fluid or as
// regular rings (u_order). Both 0..1; at 0 nothing is moved. The waves of onsets are in
// waves.glsl, for the passes that include it (the smoke answers beats only, and does not).
uniform float u_warp, u_order;

const float TAU = 6.28318530718;
const float PI = 3.14159265359;

// Where the moved picture is looked up, worked out once per frame for all the scene passes
// (position.frag) while anything is moving it: xy with the onsets' waves, zw without. When
// nothing moves the picture (u_positions_ready 0) each pass works its own out, which is then
// a few multiplications.
uniform sampler2D u_positions;
uniform int u_positions_ready;

float vnoise(vec3 x);

// The point of the composition this pixel shows, moved by the character and the energy
// state but not by the onsets' waves.
vec2 flowed() {
    vec2 pixel = vec2(v_uv.x, 1.0 - v_uv.y) * u_size;
    vec2 p = (pixel - u_centre) / u_reach;
    if (u_turbulence > 0.001) {
        // Rough sound buckles the whole picture: a broad slow warp and a fine fast tremor,
        // stronger away from the centre and with the level. Audio time is the only clock.
        float far = smoothstep(0.05, 0.9, length(p));
        vec2 broad = vec2(vnoise(vec3(p * 3.1, u_time * 0.9)), vnoise(vec3(p * 3.1 + 7.3, u_time * 0.9 + 4.0))) - 0.5;
        vec2 fine = vec2(vnoise(vec3(p * 17.0, u_time * 6.0)), vnoise(vec3(p * 17.0 + 3.1, u_time * 6.0 + 9.0))) - 0.5;
        p += u_turbulence * far * (0.085 * broad + 0.022 * (0.4 + u_level) * fine);
    }
    if (u_warp > 0.001) {
        // The whole field flows: for irregular music a broad slow current that carries
        // everything with it, for regular music rings running outwards in step. The beat
        // pushes it out a little either way.
        float r = length(p);
        vec2 out_ = r > 1e-4 ? p / r : vec2(0.0);
        vec2 flow = vec2(vnoise(vec3(p * 1.25, u_time * 0.45)), vnoise(vec3(p * 1.25 + 11.0, u_time * 0.45 + 3.0))) - 0.5;
        float rings = sin(r * 10.0 - u_time * 3.4);
        p += u_warp * (mix(0.30 * flow, 0.035 * rings * out_, u_order) - 0.03 * u_pulse * out_ * smoothstep(0.0, 0.5, r));
    }
    return p;
}

vec2 position() {
#ifndef POSITIONS_PASS
    if (u_positions_ready != 0) {
        vec4 both = texelFetch(u_positions, ivec2(gl_FragCoord.xy), 0);
#ifdef ONSET_WAVES
        return both.xy;
#else
        return both.zw;
#endif
    }
#endif
#ifdef ONSET_WAVES
    return waved(flowed());
#else
    return flowed();
#endif
}

float angle_of(vec2 p) {  // clockwise from the top, 0..TAU
    float a = atan(p.x, -p.y);
    return a < 0.0 ? a + TAU : a;
}

mat2 turn(float a) {
    float c = cos(a), s = sin(a);
    return mat2(c, -s, s, c);
}

float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}

float vnoise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(
        mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x),
            mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
        mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x),
            mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y),
        f.z);
}

// Five octaves of noise, about 0..1 with its middle near 0.5.
float fbm(vec3 p) {
    float sum = 0.0, weight = 0.5;
    for (int octave = 0; octave < 5; octave++) {
        sum += weight * vnoise(p);
        p = p * 2.03 + vec3(17.1, 3.7, 9.2);
        weight *= 0.5;
    }
    return sum / 0.96875;
}

// Ridges: bright thin lines where the noise crosses its middle, 0..1.
float ridged(vec3 p) {
    float sum = 0.0, weight = 0.5;
    for (int octave = 0; octave < 4; octave++) {
        float n = 1.0 - abs(2.0 * vnoise(p) - 1.0);
        sum += weight * n * n;
        p = p * 2.11 + vec3(5.3, 11.9, 2.6);
        weight *= 0.5;
    }
    return sum / 0.9375;
}

// Light fainter than this adds less than a fifth of one step of an 8-bit display even on
// black, at the most any pass multiplies it by: noise that would only be multiplied by less
// is not worked out. (Where a mask is exactly zero, the test is against zero instead.)
const float FAINT = 1e-5;

// How much is going on, for brightness and density: never quite nothing.
float energy() {
    return clamp(0.22 + 0.78 * u_intensity, 0.0, 1.0) * u_plasma;
}

// How far down its side of the circle an angle is: 0 at the top, 1 at the bottom, the
// same on the left as on the right.
float down(float a) {
    return (a < PI ? a : TAU - a) / PI;
}

// The measured spectrum at an angle: lows at the top, highs at the bottom, mirrored. Between
// two bands it is the straight line between them: nothing is added to what was measured.
float spectrum_at(float a) {
    float place = clamp(down(a) * 48.0 - 0.5, 0.0, 47.0);
    int lower = int(floor(place));
    int upper = min(lower + 1, 47);
    return mix(u_spectrum[lower], u_spectrum[upper], place - float(lower));
}

// The envelope of the last seconds at an angle: now at the top, older further down.
float wave_at(float a) {
    float place = clamp(down(a) * 47.0, 0.0, 47.0);
    int lower = int(floor(place));
    int upper = min(lower + 1, 47);
    return mix(u_wave[lower], u_wave[upper], place - float(lower));
}

// A thin bright line where a field crosses its middle: what a filament is made of.
float arc(float value, float width) {
    return width / (abs(value - 0.5) + width);
}
