#version 330
// The picture the view shows: the background colour, the scene, and the light the bright
// parts of it throw (a tight bloom and a wide one), brought down from open-ended
// brightness to what a display shows and encoded for it.
//
// Everything up to here is linear light, where adding two lights is adding two numbers.
// Brightness is brought down by the curve 1 - exp(-x) applied to the brightest channel,
// and the other channels are scaled with it: dark things stay dark, bright things stop
// short of clipping, and a colour keeps its hue and saturation however bright it is.
// Only the very brightest light is let a little way towards white. Outside the visualizer's own area (the header above, the sections
// below) the picture fades to the plain background.
in vec2 v_uv;
out vec4 fragment;
uniform sampler2D u_scene, u_bloom_tight, u_bloom_wide;
uniform vec3 c_background_base;
uniform float u_bloom;      // the response's gain on the bloom
uniform float u_exposure;
uniform vec2 u_area;        // top and bottom of the visualizer's area, as shares of the height
uniform int u_show;         // 0 the picture; 1 the scene alone; 2 the bloom alone (for tests)
// The energy state, over the whole picture. Each is 0 when there is none, and the picture
// is then exactly the plain one. No further buffer is used: colours are pulled apart by
// reading the scene twice more.
uniform vec2 u_size, u_centre;
uniform float u_reach;
uniform float u_chroma;       // how far colours are pulled apart
uniform float u_shock;        // how strongly onsets' waves show
uniform float u_atmosphere;   // strength of the colour atmosphere
uniform float u_contrast;     // how far light and dark are pushed apart
uniform float u_strobe;       // the beat's light over the whole picture (kept small)
uniform vec3 c_atmosphere, c_fringe_out, c_fringe_in, c_wave, c_wave_front;
uniform int u_onset_count;
uniform vec3 u_onsets[8];     // age (s), strength, seed
const float WAVE_SPEED = 2.6;

float lum(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }

vec3 encoded(vec3 linear) {
    vec3 low = linear * 12.92;
    vec3 high = 1.055 * pow(max(linear, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055;
    return mix(low, high, step(vec3(0.0031308), linear));
}

void main() {
    vec3 scene = texture(u_scene, v_uv).rgb;
    bool field = u_show == 0 && (u_chroma > 0.001 || u_shock > 0.001 || u_atmosphere > 0.001 || u_contrast > 0.001);
    float wave = 0.0, front = 0.0, r = 0.0;
    if (field) {
        vec2 p = (vec2(v_uv.x, 1.0 - v_uv.y) * u_size - u_centre) / u_reach;
        r = length(p);
        for (int i = 0; i < u_onset_count; i++) {
            float age = u_onsets[i].x;
            float width = 0.10 + 0.22 * age;
            float d = (r - 0.12 - age * WAVE_SPEED) / width;
            float ring = u_onsets[i].y * exp(-d * d) * exp(-age * 3.2);
            wave += ring;
            front += u_onsets[i].y * exp(-pow((d - 0.8) * 3.0, 2.0)) * exp(-age * 3.2);
        }
        wave *= u_shock;
        front *= u_shock;
        // Colours pulled apart along the line from the centre: more with the state, most
        // where a wave is passing. What the displaced pictures add at edges is drawn in the
        // two fringe colours; flat areas are left as they are.
        float apart = (0.010 * u_chroma + 0.022 * wave * (0.4 + u_chroma)) * min(1.5, 0.3 + r);
        if (apart > 0.0002) {
            vec2 centre = vec2(u_centre.x, u_size.y - u_centre.y) / u_size;
            vec2 off = (v_uv - centre) * apart;
            vec3 outward = texture(u_scene, v_uv - off).rgb;
            vec3 inward = texture(u_scene, v_uv + off).rgb;
            float here = lum(scene);
            scene = vec3(mix(scene.r, outward.r, 0.5), scene.g, mix(scene.b, inward.b, 0.5))
                  + c_fringe_out * max(lum(outward) - here, 0.0) * 0.9
                  + c_fringe_in * max(lum(inward) - here, 0.0) * 0.9;
        }
    }
    vec3 bloom = (texture(u_bloom_tight, v_uv).rgb * 0.45 + texture(u_bloom_wide, v_uv).rgb * 0.6) * u_bloom;
    float y = 1.0 - v_uv.y;
    float inside = smoothstep(u_area.x - 0.02, u_area.x + 0.03, y) * (1.0 - smoothstep(u_area.y - 0.02, u_area.y + 0.04, y));
    vec3 light = u_show == 1 ? scene : u_show == 2 ? bloom : (scene + bloom) * (0.25 + 0.75 * inside);
    if (field) {
        // The colour atmosphere: least in the middle, where the picture is, most towards the
        // edges, where it is dark. Then the waves' own light, and the beat's.
        light += c_atmosphere * u_atmosphere * (0.02 + 0.12 * smoothstep(0.15, 1.9, r)) * (0.3 + 0.7 * inside);
        light += (c_wave * wave * 0.35 + c_wave_front * front * 0.5) * inside;
        light += c_wave_front * u_strobe * 0.05 * inside;
    }
    light = c_background_base + light * u_exposure;
    float brightest = max(light.r, max(light.g, light.b));
    float brought = 1.0 - exp(-brightest);
    vec3 kept = light * (brought / max(brightest, 1e-5));
    kept = mix(kept, vec3(brought), 0.3 * smoothstep(2.5, 9.0, brightest));
    if (field && u_contrast > 0.001) {
        // Light and dark pushed apart, and colours a little fuller: dark areas stay dark.
        kept = mix(kept, kept * kept * (3.0 - 2.0 * kept), 0.7 * u_contrast);
        kept = max(vec3(0.0), mix(vec3(lum(kept)), kept, 1.0 + 0.45 * u_contrast));
    }
    fragment = vec4(encoded(kept), 1.0);
}
