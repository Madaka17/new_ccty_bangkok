#include "cat.h"
#include <math.h>
#include <string.h>

namespace {

const float PI_F = 3.14159265f;
const float OUT = 1.8f;       // dark outline thickness, base units
const float GROUND = 92.0f;   // base y of the ground line the cat stands on

const uint16_t BG = rgb565(0, 0, 0);
const uint16_t INK = rgb565(78, 48, 36);          // soft dark-brown outline and features
const uint16_t FUR = rgb565(255, 242, 224);       // cream fur
const uint16_t FUR_LO = rgb565(243, 218, 192);    // shaded fur
const uint16_t FUR_HI = rgb565(255, 255, 252);    // soft highlight
const uint16_t EAR_IN = rgb565(255, 178, 188);
const uint16_t CHEEK = rgb565(255, 166, 182);
const uint16_t NOSE = rgb565(238, 118, 140);
const uint16_t WHITE = rgb565(255, 255, 255);
const uint16_t COLLAR = rgb565(228, 82, 76);
const uint16_t GOLD = rgb565(255, 210, 80);
const uint16_t GOLD_D = rgb565(178, 126, 36);
const uint16_t BOX = rgb565(208, 160, 102);
const uint16_t BOX_D = rgb565(160, 114, 66);
const uint16_t TAPE = rgb565(242, 224, 170);
const uint16_t BOWL = rgb565(130, 152, 178);
const uint16_t FISH = rgb565(255, 152, 72);
const uint16_t LEAF = rgb565(124, 216, 124);
const uint16_t LEAF_D = rgb565(54, 138, 72);
const uint16_t STAR = rgb565(255, 176, 48);
const uint16_t SWEAT = rgb565(132, 208, 255);
const uint16_t ZCOL = rgb565(176, 208, 255);
const uint16_t SPARK = rgb565(255, 238, 140);
const uint16_t HALO = rgb565(60, 50, 22);
const uint16_t PUFF = rgb565(200, 216, 232);

const char* MOOD_NAMES[8] = {"happy", "hungry", "sulk", "sleep", "tired", "eat_commit", "eat_prompt", "evolve"};

struct P { float x, y; };

int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

// Stage geometry in base units (adult design). Sizes scale about the ground centre.
struct Dims { float s, headR, headY, bodyW, bodyH, bodyY, tailLen; bool collar; };

Dims dimsOf(int stage) {
    switch (stage) {
        case 1: return {0.72f, 26.0f, 44.0f, 40.0f, 34.0f, 74.0f, 0.55f, false};
        case 2: return {0.86f, 23.0f, 43.0f, 40.0f, 40.0f, 74.0f, 1.50f, false};
        default: return {0.93f, 24.0f, 42.0f, 44.0f, 36.0f, 74.0f, 1.00f, true};
    }
}

// Maps base coordinates to screen coordinates for one scene (scale, sway and bob applied).
struct Xf {
    Canvas& c;
    float s, dx, dy;
    float X(float x) const { return 50.0f + (x - 50.0f) * s + dx; }
    float Y(float y) const { return GROUND + (y - GROUND) * s + dy; }
    float L(float v) const { return v * s; }
    void circle(float x, float y, float r, uint16_t col) const { c.fillCircle(X(x), Y(y), L(r), col); }
    void rr(float cx, float cy, float w, float h, float r, uint16_t col) const {
        c.fillRoundRect(X(cx - w / 2), Y(cy - h / 2), L(w), L(h), L(r), col);
    }
    void tri(P a, P b, P d, uint16_t col) const { c.fillTriangle(X(a.x), Y(a.y), X(b.x), Y(b.y), X(d.x), Y(d.y), col); }
    void seg(P a, P b, float w, uint16_t col) const { c.line(X(a.x), Y(a.y), X(b.x), Y(b.y), L(w), col); }
};

// Filled shape with a dark outline drawn just outside it.
void dCircle(const Xf& f, float x, float y, float r, uint16_t fill) {
    f.circle(x, y, r + OUT, INK);
    f.circle(x, y, r, fill);
}

void dRR(const Xf& f, float cx, float cy, float w, float h, float r, uint16_t fill) {
    f.rr(cx, cy, w + 2 * OUT, h + 2 * OUT, r + OUT, INK);
    f.rr(cx, cy, w, h, r, fill);
}

void edges(const Xf& f, P a, P b, P d, float w, uint16_t col) {
    f.seg(a, b, w, col);
    f.seg(b, d, w, col);
    f.seg(d, a, w, col);
}

// Triangle with a rounded outline: a dark stroke around it plus a filled core.
void dTri(const Xf& f, P a, P b, P d, uint16_t fill) {
    f.tri(a, b, d, INK);
    edges(f, a, b, d, 2 * OUT, INK);
    f.circle(a.x, a.y, OUT, INK);
    f.circle(b.x, b.y, OUT, INK);
    f.circle(d.x, d.y, OUT, INK);
    f.tri(a, b, d, fill);
    edges(f, a, b, d, 2.4f, fill);
}

// Arc as a polyline with round joins, from angle a0 to a1 (radians, screen coordinates).
void arc(const Xf& f, float cx, float cy, float r, float a0, float a1, float w, uint16_t col) {
    const int N = 8;
    P prev{cx + r * cosf(a0), cy + r * sinf(a0)};
    for (int i = 1; i <= N; i++) {
        float a = a0 + (a1 - a0) * i / N;
        P cur{cx + r * cosf(a), cy + r * sinf(a)};
        f.seg(prev, cur, w, col);
        prev = cur;
    }
}

P rot(P p, P c, float th) {
    float x = p.x - c.x, y = p.y - c.y;
    float cs = cosf(th), sn = sinf(th);
    return P{c.x + x * cs - y * sn, c.y + x * sn + y * cs};
}

// Two pointed ears, tilted by tilt (-1 flat, +1 perked). Drawn before the head so its base hides.
void drawEars(const Xf& f, float hx, float hy, float R, float tilt) {
    for (int side = -1; side <= 1; side += 2) {
        P outer{hx + side * 0.62f * R, hy - 0.78f * R};
        P inner{hx + side * 0.16f * R, hy - 0.99f * R};
        P tip0{hx + side * 0.92f * R, hy - 1.5f * R};
        P mid{(outer.x + inner.x) / 2, (outer.y + inner.y) / 2};
        P tip = rot(tip0, mid, side * (-tilt) * 0.3f);
        dTri(f, outer, inner, tip, FUR);
        P g{(outer.x + inner.x + tip.x) / 3, (outer.y + inner.y + tip.y) / 3};
        auto inset = [&](P p) { return P{g.x + (p.x - g.x) * 0.55f, g.y + (p.y - g.y) * 0.55f}; };
        P ia = inset(outer), ib = inset(inner), ic = inset(tip);
        f.tri(ia, ib, ic, EAR_IN);
        edges(f, ia, ib, ic, 1.6f, EAR_IN);
    }
}

// One glossy eye centred on (ex, ey). mode: 0 open, 1 blink, 2 happy arch, 3 sleep smile, 4 lidded.
void drawEye(const Xf& f, float ex, float ey, int mode, float lx, float ly) {
    if (mode == 2) { arc(f, ex, ey + 1.5f, 3.6f, PI_F, 2 * PI_F, 2.0f, INK); return; }
    if (mode == 3) { arc(f, ex, ey - 1.5f, 3.6f, 0, PI_F, 2.0f, INK); return; }
    if (mode == 1) { f.seg(P{ex - 3.4f, ey + 0.5f}, P{ex + 3.4f, ey + 0.5f}, 1.8f, INK); return; }
    float qx = ex + lx * 0.5f, qy = ey + ly * 0.5f;   // the eye itself follows the look
    f.rr(qx, qy, 7.0f, 9.2f, 3.5f, INK);
    f.circle(qx - 1.6f + lx * 0.3f, qy - 2.7f + ly * 0.3f, 2.0f, WHITE);
    f.circle(qx + 1.7f + lx * 0.3f, qy + 2.3f + ly * 0.3f, 0.9f, WHITE);
    if (mode == 4) {   // lid covers the top of the eye
        f.rr(qx, qy - 3.0f, 8.0f, 4.0f, 0, FUR);
        f.seg(P{qx - 3.7f, qy - 0.9f}, P{qx + 3.7f, qy - 0.9f}, 1.5f, INK);
    }
}

// Face: eyes, cheeks and (when full) nose, omega mouth and whiskers. Positions follow the head.
void drawFace(const Xf& f, float hx, float hy, float R, int mood, const CatPose& p, uint32_t tMs, bool full) {
    float eyeY = hy + 0.21f * R, ex = 0.42f * R;
    int mode = 0;
    if (mood == 0) mode = 2;
    else if (mood == 2 || mood == 4) mode = 4;
    else if (mood == 3) mode = 3;
    if (p.blink && (mode == 0 || mode == 4)) mode = 1;   // blink in every awake mood, lidded ones too
    float lx = p.lookX, ly = p.lookY;
    drawEye(f, hx - ex, eyeY, mode, lx, ly);
    drawEye(f, hx + ex, eyeY, mode, lx, ly);

    float cheekR = mood == 0 ? 5.0f : 4.2f;
    f.circle(hx - 0.78f * R, hy + 0.54f * R, cheekR, CHEEK);
    f.circle(hx + 0.78f * R, hy + 0.54f * R, cheekR, CHEEK);
    if (!full) return;

    float noseY = hy + 0.42f * R, mouthY = hy + 0.5f * R;
    f.rr(hx, noseY, 5.0f, 3.6f, 1.8f, NOSE);
    if (mood == 2) {   // pout
        arc(f, hx, mouthY + 2.0f, 2.6f, PI_F, 2 * PI_F, 1.5f, INK);
    } else {           // omega mouth
        arc(f, hx - 3.5f, mouthY, 3.5f, 0, PI_F, 1.5f, INK);
        arc(f, hx + 3.5f, mouthY, 3.5f, PI_F, 0, 1.5f, INK);
    }
    for (int side = -1; side <= 1; side += 2) {
        f.seg(P{hx + side * 19.0f, noseY + 0.5f}, P{hx + side * 33.0f, noseY - 2.5f}, 1.0f, FUR_LO);
        f.seg(P{hx + side * 19.0f, noseY + 2.5f}, P{hx + side * 33.0f, noseY + 3.5f}, 1.0f, FUR_LO);
    }
}

void drawTail(const Xf& f, const Dims& d, float pos, bool curled) {
    P p0{70, 80};
    P c{curled ? 88.0f : 87.0f + 3.0f * pos, curled ? 92.0f : 86.0f};
    P e{curled ? 80.0f : 89.0f + 4.0f * pos, curled ? 90.0f : 78.0f - 14.0f * d.tailLen};
    const int N = 8;
    P pts[N + 1];
    for (int i = 0; i <= N; i++) {
        float t = i / (float)N, u = 1 - t;
        pts[i] = P{u * u * p0.x + 2 * u * t * c.x + t * t * e.x, u * u * p0.y + 2 * u * t * c.y + t * t * e.y};
    }
    for (int i = 0; i < N; i++) {
        float w = 7.0f - 3.5f * (i / (float)N);
        f.seg(pts[i], pts[i + 1], w + 2 * OUT, INK);
    }
    for (int i = 0; i < N; i++) {
        float w = 7.0f - 3.5f * (i / (float)N);
        f.seg(pts[i], pts[i + 1], w, FUR);
    }
}

void drawStar(const Xf& f, float cx, float cy, float ro, float ri, uint16_t fill, bool outline) {
    const int N = 10;
    P pts[N];
    for (int i = 0; i < N; i++) {
        float a = -PI_F / 2 + i * PI_F / 5;
        float r = (i % 2 == 0) ? ro : ri;
        pts[i] = P{cx + r * cosf(a), cy + r * sinf(a)};
    }
    if (outline) {
        P big[N];
        for (int i = 0; i < N; i++) {
            float a = -PI_F / 2 + i * PI_F / 5;
            float r = ((i % 2 == 0) ? ro : ri) + OUT;
            big[i] = P{cx + r * cosf(a), cy + r * sinf(a)};
        }
        for (int i = 0; i < N; i++) f.tri(P{cx, cy}, big[i], big[(i + 1) % N], INK);
    }
    for (int i = 0; i < N; i++) f.tri(P{cx, cy}, pts[i], pts[(i + 1) % N], fill);
}

// Mood props and effects drawn over the cat.
void drawOverlay(const Xf& f, int mood, uint32_t tMs) {
    float ph = tMs / 1000.0f;
    switch (mood) {
        case 1: {   // hungry: empty bowl and a fish thought bubble
            dRR(f, 15, 86, 20, 9, 4.5f, BOWL);
            f.rr(15, 84.5f, 14, 2.4f, 1.2f, FUR_LO);
            f.circle(77.0f, 23.0f, 1.4f, WHITE);
            f.circle(78.0f, 26.0f, 2.4f, WHITE);
            f.circle(84.0f, 14.0f, 7.0f, WHITE);
            f.rr(84, 14, 7, 4.2f, 2.1f, FISH);
            f.tri(P{87.5f, 14}, P{91.5f, 11}, P{91.5f, 17}, FISH);
            f.circle(82.0f, 13.4f, 0.8f, INK);
            break;
        }
        case 3: {   // sleep: drifting Z
            float p1 = fmodf(ph / 2.4f, 1.0f), p2 = fmodf(ph / 2.4f + 0.5f, 1.0f);
            auto z = [&](float x, float y, float s, float w) {
                f.seg(P{x - s, y - s}, P{x + s, y - s}, w, ZCOL);
                f.seg(P{x + s, y - s}, P{x - s, y + s}, w, ZCOL);
                f.seg(P{x - s, y + s}, P{x + s, y + s}, w, ZCOL);
            };
            z(80 + 2 * sinf(2 * PI_F * p1), 28 - 20 * p1, 3.2f, 1.4f);
            z(89, 16 - 10 * p2, 2.0f, 1.1f);
            break;
        }
        case 2: {   // sulk: a small "hmph" puff from the pout every 2.4 s
            float k = (tMs % 2400u) / 2400.0f / 0.7f;
            if (k < 1.0f) f.circle(60 + 3 * k, 58 - 12 * k, 1.0f + 2.0f * k, PUFF);
            break;
        }
        case 4: {   // tired: a sweat drop slides down the side of the head every 2 s
            float dy = 26.0f + 8.0f * ((tMs % 2000u) / 2000.0f);
            dCircle(f, 78, dy + 4, 3.2f, SWEAT);
            f.tri(P{74.8f, dy + 3.4f}, P{81.2f, dy + 3.4f}, P{78, dy - 4}, SWEAT);
            break;
        }
        case 5: {   // eat_commit: a green block being nibbled
            float bite = 0.5f + 0.5f * sinf(2 * PI_F * 2 * ph);
            float sz = 9.0f - 2.5f * bite;
            dRR(f, 71, 62, sz, sz, 2.0f, LEAF);
            f.rr(71, 64.5f, sz - 2.0f, 1.6f, 0.8f, LEAF_D);
            break;
        }
        case 6: {   // eat_prompt: an orange star being nibbled
            float bite = 0.5f + 0.5f * sinf(2 * PI_F * 2 * ph);
            drawStar(f, 71, 62, 6.0f - 1.2f * bite, 2.6f - 0.4f * bite, STAR, true);
            break;
        }
        case 7: {   // evolve: twinkling sparkles
            const float pos[4][2] = {{12, 18}, {88, 16}, {10, 62}, {90, 60}};
            for (int i = 0; i < 4; i++) {
                float r = 2.6f + 1.2f * sinf(2 * PI_F * ph / 0.9f + i * 1.3f);
                f.seg(P{pos[i][0] - r, pos[i][1]}, P{pos[i][0] + r, pos[i][1]}, 1.3f, SPARK);
                f.seg(P{pos[i][0], pos[i][1] - r}, P{pos[i][0], pos[i][1] + r}, 1.3f, SPARK);
            }
            break;
        }
        default: break;
    }
}

// Adult, teen and baby cat, standing on the ground line.
void drawCatBody(const Xf& f, const Dims& d, int mood, const CatPose& p, uint32_t tMs) {
    bool curled = mood == 3;
    drawTail(f, d, p.tail, curled);

    float squash = p.squash;
    float bw = d.bodyW * (1 - 0.03f * squash), bh = d.bodyH * (1 + 0.05f * squash);
    dRR(f, 50, d.bodyY, bw, bh, fminf(bw, bh) / 2 - 1, FUR);
    dRR(f, 50, d.bodyY + bh * 0.08f, bw * 0.5f, bh * 0.4f, bh * 0.2f, FUR_LO);
    f.circle(40, 86.5f, 6.2f + OUT, INK);
    f.circle(60, 86.5f, 6.2f + OUT, INK);
    f.circle(40, 86.5f, 6.2f, FUR);
    f.circle(60, 86.5f, 6.2f, FUR);

    float R = d.headR, hx = 50, hy = d.headY;
    drawEars(f, hx, hy, R, p.earTilt);
    dCircle(f, hx, hy, R, FUR);
    f.circle(hx - 0.42f * R, hy - 0.52f * R, 0.14f * R, FUR_HI);
    drawFace(f, hx, hy, R, mood, p, tMs, true);

    if (d.collar) {
        dRR(f, 50, hy + 21.5f, 26, 5.6f, 2.8f, COLLAR);
        dCircle(f, 50, hy + 27.5f, 3.2f, GOLD);
        f.seg(P{48.5f, hy + 28.4f}, P{51.5f, hy + 28.4f}, 0.9f, GOLD_D);
        f.circle(48.8f, hy + 26.2f, 0.9f, WHITE);
    }
}

// Stage 0: a cardboard box with the kitten's ears and eyes peeking over the rim.
void drawBoxKitten(const Xf& f, int mood, const CatPose& p, uint32_t tMs) {
    float hx = 50, hy = 40, R = 17;
    drawEars(f, hx, hy, R, p.earTilt);
    dCircle(f, hx, hy, R, FUR);
    f.circle(hx - 0.42f * R, hy - 0.52f * R, 0.14f * R, FUR_HI);
    drawFace(f, hx, hy, R, mood, p, tMs, false);
    dRR(f, 50, 77, 62, 30, 4, BOX);
    f.rr(50, 74, 7, 24, 0, TAPE);
    dRR(f, 50, 57, 68, 10, 3, BOX_D);
}

}  // namespace

int moodIndex(const char* mood) {
    if (!mood) return 0;
    for (int i = 0; i < 8; i++)
        if (strcmp(mood, MOOD_NAMES[i]) == 0) return i;
    return 0;
}

CatPose catPose(int stage, int mood, uint32_t tMs) {
    (void)stage;
    int m = clampi(mood, 0, 7);
    tMs %= CAT_PERIOD_MS;   // every motion repeats every CAT_PERIOD_MS, so reduce before float math
    float w = 2.0f * PI_F * (tMs / 1000.0f);
    CatPose p{};
    p.blink = (tMs % 3200u) < 140u;
    switch (m) {
        case 0:   // happy: bounce, wag
            p.bob = -3.0f * fabsf(sinf(1.5f * w));
            p.squash = 0.6f * sinf(1.5f * w);
            p.earTilt = 0.5f + 0.5f * sinf(0.5f * w);
            p.tail = sinf(2.0f * w);
            break;
        case 1:   // hungry: looks up and down at the bubble, tail swishes
            p.bob = sinf(0.5f * w);
            p.squash = 0.3f * sinf(0.25f * w);
            p.earTilt = 0.6f;
            p.tail = 0.7f * sinf(0.5f * w);
            p.lookY = -1.5f - 1.5f * sinf(0.25f * w);
            break;
        case 2: {  // sulk: sways, ears twitch every 4 s, tail flicks every 3 s
            p.sway = 1.8f * sinf(0.25f * w);
            uint32_t ear = tMs % 4000u;
            p.earTilt = (ear >= 3000u && ear < 3150u) ? 0.2f : -1.0f;
            uint32_t fl = tMs % 3000u;
            float flick = fl < 400u ? 1.4f * sinf(PI_F * fl / 400.0f) : 0.0f;
            p.tail = -0.6f + flick;
            p.squash = 0.2f * sinf(0.25f * w);
            p.lookX = 2.0f;
            break;
        }
        case 3:   // sleep: clear breathing
            p.bob = 2.2f * sinf(0.25f * w);
            p.squash = 0.8f * sinf(0.25f * w);
            p.earTilt = -0.3f;
            p.tail = -0.2f;
            break;
        case 4:   // tired: slow sway
            p.bob = 1.5f * sinf(0.25f * w);
            p.sway = 2.0f * sinf(0.25f * w);
            p.squash = 0.5f * sinf(0.25f * w);
            p.earTilt = -0.4f;
            p.tail = -0.3f + 0.2f * sinf(0.25f * w);
            break;
        case 5:
        case 6:   // eating: quick nibbles
            p.bob = -2.0f * fabsf(sinf(2.0f * w));
            p.earTilt = 0.4f;
            p.tail = 0.4f * sinf(0.5f * w);
            break;
        default:  // evolve: lifts and tail flicks
            p.bob = -2.0f + 2.0f * sinf(w);
            p.squash = 0.4f * sinf(0.5f * w);
            p.earTilt = 1.0f;
            p.tail = sinf(w);
            break;
    }
    return p;
}

void drawCat(Canvas& c, int stage, int mood, uint32_t tMs) {
    tMs %= CAT_PERIOD_MS;
    int st = clampi(stage, 0, 3), m = clampi(mood, 0, 7);
    CatPose p = catPose(st, m, tMs);
    c.clear(BG);

    if (st == 0) {
        Xf f{c, 1.0f, p.sway, p.bob};
        if (m == 7) f.circle(50, 46, 40, HALO);
        drawBoxKitten(f, m, p, tMs);
        drawOverlay(f, m, tMs);
        return;
    }

    Dims d = dimsOf(st);
    if (m == 3) {   // curled up: lower, flatter, head down
        d.headY = 50;
        d.bodyY = 80;
        d.bodyH = 28;
        d.bodyW = 48;
    }
    Xf f{c, d.s, p.sway, p.bob};
    if (m == 7) f.circle(50, 50, 42, HALO);
    drawCatBody(f, d, m, p, tMs);
    drawOverlay(f, m, tMs);
}
