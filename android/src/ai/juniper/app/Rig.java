package ai.juniper.app;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.RectF;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.TreeSet;

/** Juniper's body, the same as on the PC (claude_voice/rig.py and sprites.py, ported line by line).
 *  A pose names what she does (eyes, arms, legs, body, prop...); the rig turns it into numbers (where each
 *  hand, foot and eye should be) and springs towards them, so nothing snaps from one pose to the next.
 *  draw() paints the result in the 32-bit look: light ramp, lit and shaded rims, dark outline.
 *  Positions are in grid cells: the canvas is W x H cells, the body sits at PX..PX+18, PT..PT+14. */
final class Rig {
    static final int PX = 10, PT = 9, W = 18 + 2 * PX, H = 14 + PT, FEET = 12 + PT;
    static final int MAX_U = 28;  // pixels per cell while drawing, at most (twice the biggest size bar setting on most phones)

    static final int BODY = 0xD97757, SHADE = 0xB4583A, EYE = 0x1E1B18, MOUTH = 0x5A2416, CHEEK = 0xE9967A,
            SHINE = 0xFFFFFF, TONGUE = 0xE85C6A, OUTLINE = 0x3B1C12;

    /** What she is doing right now, as the PC's pose dict. */
    static final class Pose {
        String eyes = "open", mouth = "", arms = "out", legs = "stand", body = "normal", prop = "";
        int look, lookY, pframe;
        float bob, tilt;
        boolean blush;
    }

    // -- what springs: omega (how fast) and zeta (how bouncy; under 1 overshoots a little) --------------
    private static final int TOP = 0, BOTTOM = 1, LEFT = 2, RIGHT = 3, DY = 4, LEG = 5, LARM = 9, RARM = 16, LOOK = 23,
            EY = 24, MY = 25, EYEL = 26, EYER = 30, MW = 34, MH = 35, LEAN = 36, CHEEKS = 37, COVER = 38, WALK = 39, N = 40;
    private static final int EX = 0, EYY = 1, HX = 2, HY = 3, TH = 4, AX = 5, AY = 6;  // offsets within an arm
    private static final float[] W2 = new float[N], Z2 = new float[N];

    static {
        float[][] parts = new float[N][];
        for (int i = 0; i < 4; i++) parts[i] = new float[]{30, i == 1 ? .7f : .6f};
        parts[DY] = new float[]{24, .75f};
        for (int i = 0; i < 4; i++) parts[LEG + i] = new float[]{42, .9f};
        for (int i = 0; i < 14; i++) parts[LARM + i] = new float[]{27, .68f};
        parts[LOOK] = parts[EY] = parts[MY] = new float[]{26, .9f};
        for (int i = 0; i < 8; i++) parts[EYEL + i] = new float[]{55, 1};
        parts[MW] = parts[MH] = new float[]{50, 1};
        parts[LEAN] = new float[]{14, .55f};
        parts[CHEEKS] = new float[]{12, 1};
        parts[COVER] = new float[]{26, .9f};
        parts[WALK] = new float[]{14, 1};
        for (int i = 0; i < N; i++) {
            W2[i] = parts[i][0] * parts[i][0];
            Z2[i] = 2 * parts[i][1] * parts[i][0];
        }
    }

    // -- the parts tables (sprites.py) --------------------------------------------------------------------
    private static final HashMap<String, int[]> BODIES = new HashMap<>(), LEGS = new HashMap<>();
    private static final HashMap<String, String[]> ARMS = new HashMap<>();
    private static final HashMap<String, float[]> ARM = new HashMap<>();
    private static final HashMap<String, float[][]> EYES = new HashMap<>();
    private static final HashMap<String, int[][][]> EYE_ART = new HashMap<>();
    private static final HashMap<String, int[][]> MOUTH_ART = new HashMap<>();
    private static final int[] LEG_X = {5, 7, 10, 12};
    private static final List<String> HEAD = Arrays.asList("question", "dots", "spark", "bulb", "partyhat", "nightcap", "headphones"),
            FACE = Arrays.asList("sunglasses", "spyglass"),
            MOVING = Arrays.asList("yoyo", "plane", "bubbles", "kite", "watering", "bat", "headphones");

    private static void arms(String name, String l, String r) { ARMS.put(name, new String[]{l, r}); }

    private static int[][] cells(int... xy) {
        int[][] out = new int[xy.length / 2][];
        for (int i = 0; i < out.length; i++) out[i] = new int[]{xy[2 * i], xy[2 * i + 1]};
        return out;
    }

    static {
        BODIES.put("normal", new int[]{3, 9, 4, 13});
        BODIES.put("tall", new int[]{2, 9, 5, 12});
        BODIES.put("squash", new int[]{4, 9, 3, 14});
        BODIES.put("flat", new int[]{7, 11, 2, 15});
        // the lowest row of each leg (x = 5, 7, 10, 12), -1 = no leg
        LEGS.put("stand", new int[]{11, 11, 11, 11});
        LEGS.put("walk1", new int[]{11, 10, 11, 10});
        LEGS.put("walk2", new int[]{10, 11, 10, 11});
        LEGS.put("jump", new int[]{10, 10, 10, 10});
        LEGS.put("dangle", new int[]{12, 11, 11, 12});
        LEGS.put("tap", new int[]{11, 11, 11, 10});
        LEGS.put("sit", new int[]{-1, -1, -1, -1});
        LEGS.put("none", new int[]{-1, -1, -1, -1});
        LEGS.put("hang1", new int[]{13, 12, 13, 12});
        LEGS.put("hang2", new int[]{12, 13, 12, 13});
        arms("out", "mid", "mid"); arms("up", "up", "up"); arms("down", "low", "low"); arms("wave", "mid", "up");
        arms("wave2", "mid", "high"); arms("swing1", "low", "mid"); arms("swing2", "mid", "low"); arms("shrug", "high", "high");
        arms("point", "mid", "far"); arms("hips", "hip", "hip"); arms("cover", "cover", "cover");
        arms("flail1", "up", "low"); arms("flail2", "low", "up");
        // arm: elbow, hand (cells outwards from the body's edge, down from arm height), thickness
        ARM.put("mid", new float[]{.6f, 1, 1.15f, 1, 1.9f});
        ARM.put("up", new float[]{.6f, -1.3f, 1.5f, -3.2f, 1.3f});
        ARM.put("high", new float[]{.6f, -.2f, 1.5f, -1.3f, 1.3f});
        ARM.put("low", new float[]{.3f, .9f, .6f, 2.3f, 1.2f});
        ARM.put("far", new float[]{1.2f, .75f, 2.5f, .6f, 1.3f});
        ARM.put("hip", new float[]{1.5f, 1.2f, .2f, 2.6f, 1.1f});
        ARM.put("cover", new float[]{.5f, -.2f, .1f, -.5f, 1.3f});
        // eyes that are plain blocks: (x, y, w, h) from the eye's cell, left and right
        EYES.put("open", new float[][]{{0, 0, 1, 2}, {0, 0, 1, 2}});
        EYES.put("wide", new float[][]{{-1, 0, 2, 2}, {0, 0, 2, 2}});
        EYES.put("sparkle", new float[][]{{-1, 0, 2, 2}, {0, 0, 2, 2}});
        EYES.put("closed", new float[][]{{-1, 1.1f, 2, .8f}, {0, 1.1f, 2, .8f}});
        EYES.put("half", new float[][]{{0, 1, 1, 1}, {0, 1, 1, 1}});
        EYES.put("squint", new float[][]{{-1, .55f, 2, 1}, {0, .55f, 2, 1}});
        EYES.put("skeptic", new float[][]{{-1, -.3f, 2, 2.3f}, {0, .7f, 2, 1}});
        EYES.put("wink", new float[][]{{0, 0, 1, 2}, {0, 1.1f, 2, .8f}});
        // eyes drawn from several blocks
        int[][] happy = cells(-1, 1, 0, 0, 1, 1), x = cells(-1, 0, 1, 0, 0, 1, -1, 2, 1, 2);
        EYE_ART.put("happy", new int[][][]{happy, happy});
        EYE_ART.put("sad", new int[][][]{cells(0, 0, 0, 1, -1, 1, 1, -1), cells(0, 0, 0, 1, 1, 1, -1, -1)});
        EYE_ART.put("angry", new int[][][]{cells(-1, -1, 0, 0, 0, 1), cells(1, -1, 0, 0, 0, 1)});
        EYE_ART.put("laugh", new int[][][]{cells(-1, 0, 0, 1, -1, 2), cells(1, 0, 0, 1, 1, 2)});
        EYE_ART.put("x", new int[][][]{x, x});
        MOUTH_ART.put("smile", cells(-1, -1, 0, 0, 1, 0, 2, -1));
        MOUTH_ART.put("frown", cells(-1, 0, 0, -1, 1, -1, 2, 0));
        MOUTH_ART.put("grin", cells(-1, -1, 0, -1, 1, -1, 2, -1, 0, 0, 1, 0));
        MOUTH_ART.put("tongue", cells(-1, -1, 0, 0, 1, 0, 2, -1));
        MOUTH_ART.put("wobble", cells(-1, 0, 0, -1, 1, 0, 2, -1));
    }

    /** Where the hand at the end of an arm is (sprites._hand). */
    private static int[] hand(String kind, int side, int edge, int ay) {
        int a = edge + side, b = edge + 2 * side;
        switch (kind) {
            case "up": return new int[]{b, ay - 4};
            case "high": return new int[]{b, ay - 2};
            case "low": return new int[]{a, ay + 2};
            case "far": return new int[]{b + side, ay};
            case "hip": return new int[]{b, ay + 1};
            case "cover": return new int[]{a, ay - 1};
            default: return new int[]{b, ay};
        }
    }

    // -- props: original pixel-art items she pulls out and plays with ---------------------------------
    private static final HashMap<Character, Integer> PAL = new HashMap<>();
    private static final class Prop {
        final String anchor; final int dx, dy; final String[][] frames;
        Prop(String anchor, int dx, int dy, String[]... frames) { this.anchor = anchor; this.dx = dx; this.dy = dy; this.frames = frames; }
    }
    private static final HashMap<String, Prop> PROPS = new HashMap<>();
    private static final HashMap<String, String[]> ART = new HashMap<>();  // pieces that move by themselves

    private static String[] a(String... rows) { return rows; }

    static {
        String pal = "K1E1B18 WFFFFFF LC9CED6 S7A818C D3A3F47 RE0464E YF2C84B B4A90E2 C8FD3F4 G4CAF50 g2E7D32 N8B5A2B "
                + "nC68B59 PF48FB1 M9C6ADE OF39C34 TF5E6C8 wE8EEF5";
        for (String e : pal.split(" ")) PAL.put(e.charAt(0), Integer.parseInt(e.substring(1), 16));
        PROPS.put("chai", new Prop("hand", 0, -3, a(".L.L", "L.L.", "nnnn", "NnnN", ".NN."), a("L.L.", ".L.L", "nnnn", "NnnN", ".NN.")));
        PROPS.put("popcorn", new Prop("lhand", -4, -2, a(".....", ".Y.Y.", "YWYWY", "RWRWR", "RWRWR", ".RWR."),
                a("..Y..", "Y.Y..", "YWYWY", "RWRWR", "RWRWR", ".RWR.")));
        PROPS.put("book", new Prop("chest", -3, 1, a("BWWKWWB", "BWLKLWB", "BWWKWWB", "BBBBBBB"), a("BWWKWWB", "BWWKLWB", "BWLKWWB", "BBBBBBB")));
        PROPS.put("umbrella", new Prop("hand", -3, -6, a("..RRR..", ".RRRRR.", "RWRWRWR", "...N...", "...N...", "...N...", "..NN..."),
                a("..WWW..", ".WRWRW.", "WRWRWRW", "...N...", "...N...", "...N...", "..NN...")));
        PROPS.put("balloon", new Prop("hand", -2, -9, a(".RR.", "RWRR", "RRRR", "RRRR", ".RR.", "..R.", "..K.", ".K..", "..K.", "..K."),
                a(".RR.", "RWRR", "RRRR", "RRRR", ".RR.", "..R.", ".K..", "..K.", ".K..", "..K.")));
        PROPS.put("icecream", new Prop("hand", -1, -5, a(".PP.", "PPWP", "PPPP", "nNnN", ".nN.", ".Nn.", "..n."),
                a("....", ".PP.", "PPPP", "nNnN", ".nN.", ".Nn.", "..n.")));
        PROPS.put("magnifier", new Prop("hand", -4, -4, a(".SS..", "SCCS.", "SCWS.", ".SSN.", "...NN"), a(".SS..", "SWCS.", "SCCS.", ".SSN.", "...NN")));
        PROPS.put("guitar", new Prop("chest", -4, -2, a("......KK", ".....N..", "....N...", ".OON....", "OOKOO...", "OOOOO...", ".OOO...."),
                a("......KK", ".....N..", "....N.Y.", ".OON....", "OOKOO..Y", "OOOOO...", ".OOO....")));
        PROPS.put("camera", new Prop("chest", -2, -3, a(".DD..", "DDDDD", "DCWCD", "DDDDD"), a("W.W.W", ".DD..", "DDDDD", "DWWWD", "DDDDD", "W.W.W")));
        PROPS.put("bulb", new Prop("head", -2, -7, a(".YYY.", "YWYYY", "YYYYY", ".YYY.", "..S..", ".SSS."), a("Y.Y.Y", ".YYY.", "YWYYY", "YYYYY", ".YYY.", ".SSS.")));
        PROPS.put("poof", new Prop("hand", -2, -2, a("..W..", ".W.W.", "W.Y.W", ".W.W.", "..W.."), a("W...W", "..Y..", ".YWY.", "..Y..", "W...W")));
        PROPS.put("question", new Prop("head", -1, -6, a(".YY.", "Y..Y", "..Y.", "....", "..Y."), a(".YY.", "Y..Y", "..Y.", "....", "..Y.")));
        PROPS.put("dots", new Prop("head", -3, -3, a("W......"), a("W..W..."), a("W..W..W")));
        PROPS.put("spark", new Prop("head", -3, -6, a("...Y...", ".Y.Y.Y.", "..Y.Y..", "......."), a("Y..Y..Y", ".Y...Y.", ".......", "Y.....Y")));
        PROPS.put("partyhat", new Prop("head", -2, -5, a("..Y..", "..M..", ".MYM.", ".YMY.", "MYMYM"), a("..W..", "..M..", ".MYM.", ".YMY.", "MYMYM")));
        ART.put("yoyo", a("RR", "RR"));
        ART.put("plane", a("L....", ".LWWW", "L...."));
        ART.put("bubble", a(".C.", "C.C", ".C."));
        ART.put("wand", a("C", "S"));
        ART.put("kite", a("..R..", ".RYR.", "RYGYR", ".RYR.", "..R..", "..M..", ".M...", "..M.."));
        ART.put("can", a(".SSS...", "SSSSS.S", "SSSSSS.", ".SSS..."));
        ART.put("drop", a("C"));
        ART.put("flower", a(".R.", "RYR", ".R."));
        ART.put("bat", a("KKTTTTT", "KKTTTTT"));
        ART.put("ball", a("RR", "RR"));
        ART.put("note", a("..KK", "..K.", "..K.", "KKK.", "KKK."));
    }

    private static String anchor(String prop) {
        if (HEAD.contains(prop)) return "head";
        if (FACE.contains(prop)) return "face";
        Prop p = PROPS.get(prop);
        return p == null ? "hand" : p.anchor;
    }

    private static float smooth(float x) {
        x = Math.min(1f, Math.max(0f, x));
        return x * x * (3 - 2 * x);
    }

    // -- state ------------------------------------------------------------------------------------------
    private float[] p;
    private final float[] v = new float[N], tgt = new float[N];
    private String eyes = "open", mouth = "";
    private float eyeOpen = 1, mouthOpen = 1, phase;
    private int dir = 1;
    private String prop = "";
    private float propSize, propV, propT, artFade = 1;
    private Art artNow, artOld;
    boolean moving;  // still on its way to the pose

    private static final class Art {
        final String prop, body, arms, key; final int frame, look, lookY;
        Art(String prop, int frame, String body, String arms, int look, int lookY) {
            this.prop = prop; this.frame = frame; this.body = body; this.arms = arms; this.look = look; this.lookY = lookY;
            key = prop + "|" + frame + "|" + body + "|" + arms + "|" + look + "|" + lookY;
        }
        @Override public boolean equals(Object o) { return o instanceof Art && ((Art) o).key.equals(key); }
        @Override public int hashCode() { return key.hashCode(); }
    }

    // -- motion -----------------------------------------------------------------------------------------
    private float[] target(Pose f, boolean walking, float lean) {
        int[] b = BODIES.containsKey(f.body) ? BODIES.get(f.body) : BODIES.get("normal");
        int top = b[0], bottom = b[1], left = b[2], right = b[3];
        int[] legs = LEGS.get(f.legs);
        int lookY = f.eyes.equals("up") ? -1 : f.lookY;
        int ey = Math.min(Math.max(top + 2 + lookY, top + 1), bottom - 2);
        String[] kinds = ARMS.containsKey(f.arms) ? ARMS.get(f.arms) : ARMS.get("out");
        float[] t = tgt;
        t[TOP] = top; t[BOTTOM] = bottom + 1; t[LEFT] = left; t[RIGHT] = right + 1;
        t[DY] = (f.legs.equals("sit") || f.legs.equals("hang1") || f.legs.equals("hang2") ? 2 : 0) + f.bob;
        t[LOOK] = f.look; t[EY] = ey - top; t[MY] = Math.min(ey + 3, bottom) - top; t[LEAN] = lean;
        t[CHEEKS] = f.blush || f.eyes.equals("happy") ? 1 : 0;
        t[COVER] = f.arms.equals("cover") ? 1 : 0;
        t[WALK] = walking ? 1 : 0;
        t[MW] = 2;
        t[MH] = f.mouth.equals("small") ? 1 : f.mouth.equals("open") ? 2 : 0;
        for (int i = 0; i < 4; i++) t[LEG + i] = legs != null && legs[i] >= 0 ? legs[i] + 1 : 10;
        for (int s = 0; s < 2; s++) {
            int base = s == 0 ? LARM : RARM, side = s == 0 ? -1 : 1, edge = s == 0 ? left : right;
            float[] arm = ARM.get(kinds[s]);
            System.arraycopy(arm, 0, t, base, 5);
            int[] hd = hand(kinds[s], side, edge, 0);  // the cell props are held at
            t[base + AX] = hd[0] - edge;
            t[base + AY] = hd[1];
        }
        float[][] box = EYES.containsKey(f.eyes) ? EYES.get(f.eyes) : EYES.get("open");
        System.arraycopy(box[0], 0, t, EYEL, 4);
        System.arraycopy(box[1], 0, t, EYER, 4);
        return t;
    }

    /** Move on by dt seconds towards pose f. moved = cells walked since last time (signed). */
    void update(Pose f, float dt, float moved, boolean walking, float lean) {
        float[] t = target(f, walking, lean);
        if (p == null) p = t.clone();
        String e0 = eyes, m0 = mouth, p0 = prop;
        float far = 0;
        for (int i = 0; i < N; i++) far = Math.max(far, Math.abs(t[i] - p[i]));
        if (dt > 0.04f && far > 1.2f) dt = 1 / 60f;  // a new pose after a slow frame: start gently, don't jump
        int n = Math.max(1, (int) Math.ceil(dt * 240));
        float h = dt / n;
        for (int k = 0; k < n; k++)
            for (int i = 0; i < N; i++) {
                v[i] += h * (W2[i] * (t[i] - p[i]) - Z2[i] * v[i]);
                p[i] += h * v[i];
            }
        if (walking) {
            phase = (phase + Math.abs(moved) / 3.6f) % 1f;
            dir = moved > 0 ? 1 : moved < 0 ? -1 : dir;
        }
        // eyes and mouth change shape the way cartoons do: squeeze shut, then open as the new shape
        String want = f.eyes.equals("up") ? "open" : f.eyes;
        if ((EYES.containsKey(want) && EYES.containsKey(eyes)) || want.equals(eyes)) {  // blocks can change size without closing
            eyes = want;
            eyeOpen = Math.min(1f, eyeOpen + dt / 0.07f);
        } else if ((eyeOpen -= dt / 0.045f) <= 0) {
            if (EYES.containsKey(want)) snap(t, EYEL, 8);  // the blocks start in place, not sliding in from an old shape
            eyes = want;
            eyeOpen = 0.15f;
        }
        want = MOUTH_ART.containsKey(f.mouth) ? f.mouth : "";
        if (want.equals(mouth)) mouthOpen = Math.min(1f, mouthOpen + dt / 0.07f);
        else if ((mouthOpen -= dt / 0.045f) <= 0) {
            if (want.isEmpty()) snap(t, MW, 2);
            mouth = want;
            mouthOpen = 0.15f;
        }
        updateProp(f, dt);
        float speed = 0;
        for (int i = 0; i < N; i++) speed = Math.max(speed, Math.abs(v[i]));
        far = 0;
        for (int i = 0; i < N; i++) far = Math.max(far, Math.abs(t[i] - p[i]));
        moving = speed > 2.2f || far > .5f || !e0.equals(eyes) || !m0.equals(mouth) || !p0.equals(prop)
                || Math.min(eyeOpen, mouthOpen) < 1 || !f.prop.equals(prop)
                || (!prop.isEmpty() && (Math.abs(1 - propSize) > .03f || artFade < 1));
    }

    private void snap(float[] t, int from, int count) {
        for (int i = from; i < from + count; i++) { p[i] = t[i]; v[i] = 0; }
    }

    /** Holding something with moving pieces. */
    boolean playing() { return MOVING.contains(prop); }

    private void updateProp(Pose f, float dt) {
        String want = f.prop;
        propT += dt;
        if (!want.equals(prop)) {  // put the old one away, then take out the new one
            propSize -= dt / 0.09f;
            if (propSize > 0 && !prop.isEmpty()) return;
            prop = want; propSize = 0; propV = 0; propT = 0;
            artNow = artOld = null;
        }
        if (prop.isEmpty()) return;
        int n = Math.max(1, (int) Math.ceil(dt * 240));
        for (int k = 0; k < n; k++) {  // pops out with a little bounce
            propV += dt / n * (900 * (1 - propSize) - 36 * propV);
            propSize += dt / n * propV;
        }
        Art art = new Art(prop, MOVING.contains(prop) ? 0 : f.pframe, f.body, f.arms, f.look, f.lookY);
        if (!art.equals(artNow)) {
            if (artNow != null && art.frame != artNow.frame) { artOld = artNow; artFade = 0; }
            artNow = art;
        }
        artFade = Math.min(1f, artFade + dt / 0.11f);
    }

    // -- drawing ----------------------------------------------------------------------------------------
    private int u;
    private Bitmap img;
    private Canvas cv;
    private int[] px = new int[0];
    private boolean[] solid = new boolean[0];
    private long drawn = Long.MIN_VALUE;
    final RectF extent = new RectF();  // what the last picture covers, in its pixels
    private final HashMap<String, Pic> pics = new HashMap<>();
    private final Paint fill = new Paint(), line = new Paint(), atop = new Paint(), under = new Paint(), under2 = new Paint(),
            copy = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final Path path = new Path();
    private float lean, top, bottom, swing;  // this frame's, for the props

    Rig() {
        fill.setStyle(Paint.Style.FILL);
        fill.setColor(0xFF00FF00);
        line.setStyle(Paint.Style.STROKE);
        line.setStrokeCap(Paint.Cap.ROUND);
        line.setColor(0xFF00FF00);
        atop.setStyle(Paint.Style.FILL);
        atop.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SRC_ATOP));  // the face only goes on the body
        under.setStyle(Paint.Style.FILL_AND_STROKE);
        under.setStrokeJoin(Paint.Join.ROUND);
        under.setStrokeCap(Paint.Cap.ROUND);
        under.setColor(0xFF000000 | OUTLINE);
        under.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.DST_OVER));  // the outline goes behind it
        under2.set(under);
        under2.setStyle(Paint.Style.STROKE);
        for (Paint q : new Paint[]{fill, line, atop, under, under2}) q.setAntiAlias(false);
    }

    /** The picture, W*u x H*u pixels; draw() updates it. */
    Bitmap picture() { return img; }

    /** The cell size to draw at for a mascot shown at `scale` pixels per cell: twice that, shrunk on show. */
    static int unitFor(float scale) { return Math.max(4, Math.min(MAX_U, Math.round(scale * 2))); }

    /** Paint her as she is now at u pixels per cell. False if it would look the same as last time. */
    boolean draw(int u) {
        if (p == null) return false;
        if (u != this.u || img == null) {
            this.u = u;
            pics.clear();
            img = Bitmap.createBitmap(W * u, H * u, Bitmap.Config.ARGB_8888);
            cv = new Canvas(img);
            drawn = Long.MIN_VALUE;
        }
        boolean busy = !prop.isEmpty() && (MOVING.contains(prop) || artFade < 1);
        long s = 17;
        for (float q : p) s = s * 31 + Math.round(q * u);
        s = s * 31 + eyes.hashCode(); s = s * 31 + Math.round(eyeOpen * 100); s = s * 31 + mouth.hashCode();
        s = s * 31 + Math.round(mouthOpen * 100); s = s * 31 + Math.round(phase * 60); s = s * 31 + dir;
        s = s * 31 + prop.hashCode(); s = s * 31 + Math.round(propSize * 50);
        s = s * 31 + (artNow == null ? 0 : artNow.key.hashCode()) + (artOld == null ? 0 : artOld.key.hashCode() * 7)
                + Math.round(artFade * 20);
        s = s * 31 + (busy ? Float.floatToIntBits(propT) : 0);
        if (s == drawn) return false;
        drawn = s;
        img.eraseColor(Color.TRANSPARENT);
        critter();
        if (!prop.isEmpty() && artNow != null) props();
        return true;
    }

    private float X(float x, float y) { return (x + lean * (12 - y) + PX) * u; }  // cells -> pixels, leaning
    private float Y(float y) { return (y + PT) * u; }

    /** A block of cells, corners rounded by r cells, as a polygon (leaning with the body). */
    private Path block(float x, float y, float bw, float bh, float r) {
        path.reset();
        if (bw <= 0.02f || bh <= 0.02f) return path;
        if (r > 0) {
            r = Math.min(r, Math.min(bw / 2, bh / 2));
            float[][] corners = {{x + bw - r, y + bh - r}, {x + r, y + bh - r}, {x + r, y + r}, {x + bw - r, y + r}};
            boolean first = true;
            for (int q = 0; q < 4; q++)
                for (int k = 0; k < 5; k++) {
                    double ang = Math.PI / 2 * (q + k / 4.0);
                    float cx = corners[q][0] + r * (float) Math.cos(ang), cy = corners[q][1] + r * (float) Math.sin(ang);
                    if (first) path.moveTo(X(cx, cy), Y(cy)); else path.lineTo(X(cx, cy), Y(cy));
                    first = false;
                }
        } else {
            path.moveTo(X(x, y), Y(y));
            path.lineTo(X(x + bw, y), Y(y));
            path.lineTo(X(x + bw, y + bh), Y(y + bh));
            path.lineTo(X(x, y + bh), Y(y + bh));
        }
        path.close();
        return path;
    }

    private void face(int colour, float x, float y, float bw, float bh, float r) {
        atop.setColor(0xFF000000 | colour);
        cv.drawPath(block(x, y, bw, bh, r), atop);
    }

    private void critter() {
        // walking: each foot plants, slides back under the body, lifts and swings forward again
        float walk = Math.min(1f, Math.max(0f, p[WALK]));
        float[] fdx = new float[4], flift = new float[4];
        for (int i = 0; i < 4; i++) {
            float c = (phase + (i == 1 || i == 3 ? 0.5f : 0f)) % 1f, dx, lift;
            if (c < 0.5f) { dx = 1 - 4 * c; lift = 0; }
            else { float s = (c - 0.5f) * 2; dx = 2 * smooth(s) - 1; lift = (float) Math.sin(Math.PI * s); }
            fdx[i] = dx * 0.7f * dir * walk;
            flift[i] = lift * walk;
        }
        swing = (float) Math.sin(2 * Math.PI * phase) * walk;
        float dy = p[DY] - 0.38f * walk * (1 - (float) Math.cos(4 * Math.PI * phase)) / 2;
        lean = p[LEAN];
        top = p[TOP] + dy;
        bottom = p[BOTTOM] + dy;
        float left = p[LEFT], right = p[RIGHT];

        // only work on the part of the picture she can reach
        int x0 = (PX - 6) * u, x1 = (PX + 24) * u;
        int y0 = Math.max(0, (int) ((PT + Math.min(top, top + 3 + Math.min(p[LARM + HY], p[RARM + HY])) - 2) * u)), y1 = H * u;
        int w = x1 - x0, h = y1 - y0, e = Math.max(1, u / 2);

        // the silhouette: legs, arms, body
        float ay = top + 3;
        Path[] shapes = new Path[6];
        int nShapes = 0;
        for (int i = 0; i < 4; i++) {
            float end = p[LEG + i] - 0.95f * flift[i];
            if (end > bottom + 0.05f) {
                float start = Math.min(bottom - 1.2f, end - 1);
                shapes[nShapes++] = new Path(block(LEG_X[i] + fdx[i], start, 1, end - start, .22f));
            }
        }
        shapes[nShapes++] = new Path(block(left, top, right - left, bottom - top, .6f));
        float[][] arms = new float[2][];
        for (int s = 0; s < 2; s++) {
            int base = s == 0 ? LARM : RARM, side = s == 0 ? -1 : 1;
            float edge = s == 0 ? left : right, sw = s == 0 ? -swing : swing;
            arms[s] = new float[]{
                    X(edge - side * .7f, ay + .7f), Y(ay + .7f),
                    X(edge + side * p[base + EX], ay + p[base + EYY] + .3f * sw), Y(ay + p[base + EYY] + .3f * sw),
                    X(edge + side * p[base + HX], ay + p[base + HY] + .7f * sw), Y(ay + p[base + HY] + .7f * sw),
                    Math.max(1, Math.round(p[base + TH] * u))};
        }
        for (int i = 0; i < nShapes; i++) cv.drawPath(shapes[i], fill);
        for (float[] a : arms) {
            line.setStrokeWidth(a[6]);
            cv.drawLine(a[0], a[1], a[2], a[3], line);
            cv.drawLine(a[2], a[3], a[4], a[5], line);
        }

        if (px.length < w * h) { px = new int[w * h]; solid = new boolean[w * h]; }
        img.getPixels(px, 0, w, x0, y0, w, h);
        int minX = w, minY = h, maxX = -1, maxY = -1;
        for (int i = 0; i < w * h; i++) {
            boolean in = (px[i] & 0xFF00) != 0;
            solid[i] = in;
            if (in) {
                int xx = i % w, yy = i / w;
                if (xx < minX) minX = xx;
                if (xx > maxX) maxX = xx;
                if (yy < minY) minY = yy;
                if (yy > maxY) maxY = yy;
            }
        }
        // flat colours with a top-to-bottom light ramp, darker along the belly; light catches edges facing
        // up-left, shadow pools on edges facing down-right
        for (int yy = 0; yy < h; yy++) {
            float ys = (float) (yy + y0) / u - PT;
            float ramp = 0.10f - 0.22f * Math.min(1f, Math.max(0f, (ys - top) / Math.max(1f, 12 - top)));
            int c = ys >= bottom - 1 && ys < bottom ? SHADE : BODY;
            int r = lit((c >> 16) & 255, ramp), g = lit((c >> 8) & 255, ramp), b = lit(c & 255, ramp);
            int base = 0xFF000000 | r << 16 | g << 8 | b;
            int dark = 0xFF000000 | sat(r * .72f) << 16 | sat(g * .72f) << 8 | sat(b * .72f);
            int shine = 0xFF000000 | sat(r * .65f + 89) << 16 | sat(g * .65f + 89) << 8 | sat(b * .65f + 89);
            int row = yy * w;
            for (int xx = 0; xx < w; xx++) {
                int i = row + xx;
                if (!solid[i]) { px[i] = 0; continue; }
                boolean nearDR = xx + e >= w || !solid[i + e] || yy + e >= h || !solid[i + e * w];
                boolean nearUL = xx - e < 0 || !solid[i - e] || yy - e < 0 || !solid[i - e * w];
                px[i] = nearDR ? dark : nearUL ? shine : base;
            }
        }
        img.setPixels(px, 0, w, x0, y0, w, h);

        drawFace(left, right);

        // dark outline round the whole silhouette
        under.setStrokeWidth(2 * e);
        for (int i = 0; i < nShapes; i++) cv.drawPath(shapes[i], under);
        for (float[] a : arms) {
            under2.setStrokeWidth(a[6] + 2 * e);
            cv.drawLine(a[0], a[1], a[2], a[3], under2);
            cv.drawLine(a[2], a[3], a[4], a[5], under2);
        }
        if (maxX >= 0) extent.set(x0 + minX - e, y0 + minY - e, x0 + maxX + 1 + e, y0 + maxY + 1 + e);
        else extent.setEmpty();
    }

    private static int lit(int c, float ramp) { return (int) (ramp > 0 ? c + (255 - c) * ramp : c * (1 + ramp)); }
    private static int sat(float c) { return Math.max(0, Math.min(255, Math.round(c))); }

    private void drawFace(float left, float right) {
        float look = p[LOOK], ey = top + p[EY];
        float lx = left + 2 + look, rx = right - 3 + look;
        float k = Math.min(1f, p[CHEEKS]);
        if (k > 0.03f)
            for (float x : new float[]{left + Math.max(look, 0), right - 1 + Math.min(look, 0)})
                face(CHEEK, x + .5f - .5f * k, ey + 2.5f - .5f * k, k, k, .2f);
        k = eyeOpen;
        for (int side = 0; side < 2; side++) {
            float x = side == 0 ? lx : rx;
            int base = side == 0 ? EYEL : EYER;
            int[][] art = EYE_ART.containsKey(eyes) ? EYE_ART.get(eyes)[side] : null;
            if (art != null) {
                for (int[] c : art) face(EYE, x + c[0], ey + 1 + (c[1] - 1) * k + .5f * (1 - k), 1, k, 0);
            } else {
                float bx = p[base], by = p[base + 1], bw = p[base + 2], bh = p[base + 3];
                face(EYE, x + bx, ey + by + bh * (1 - k) / 2, bw, bh * k, 0);
                if (eyes.equals("sparkle") && k > .9f) face(SHINE, x + bx + .1f, ey + by + .1f, .9f, .9f, 0);
            }
        }
        k = Math.min(1f, p[COVER]);
        if (k > .03f) {  // paws sliding up over the eyes
            int paw = 0xBB5C3C;  // SHADE * 1.04
            for (float x : new float[]{lx - 1, rx}) {
                face(OUTLINE, x - .15f, ey + (1 - k) * 4 - .15f, 2.3f, 2.3f, .6f);
                face(paw, x, ey + (1 - k) * 4, 2, 2, .5f);
            }
        }
        float mx = (left + right) / 2 - 1 + look, my = top + p[MY];
        k = mouthOpen;
        if (!mouth.isEmpty()) {
            for (int[] c : MOUTH_ART.get(mouth)) face(MOUTH, mx + c[0], my + c[1] * k + .5f * (1 - k), 1.02f, k, 0);
            if (mouth.equals("tongue")) face(TONGUE, mx + 1, my + 1, 1, k, 0);
        } else if (p[MH] > .06f) {
            float mh = Math.min(p[MH], 2.2f) * k;
            face(MOUTH, mx, my + 1 - mh, p[MW], mh, 0);
        }
    }

    // -- props --------------------------------------------------------------------------------------------
    private static final class Pic {
        final Bitmap bmp; final int x, y; final float hangX, hangY;
        Pic(Bitmap bmp, int x, int y, float hangX, float hangY) { this.bmp = bmp; this.x = x; this.y = y; this.hangX = hangX; this.hangY = hangY; }
    }

    /** pixel32.render: a grid of colours (-1 = none), doubled with Scale2x, lit, shaded and outlined, u px per cell. */
    static Bitmap render32(int[][] grid, int u) {
        int gh = grid.length, gw = grid[0].length;
        TreeSet<Integer> set = new TreeSet<>();
        for (int[] row : grid) for (int c : row) if (c >= 0) set.add(c);
        Integer[] colours = set.toArray(new Integer[0]);
        HashMap<Integer, Integer> index = new HashMap<>();
        float[][] pal = new float[colours.length + 1][3];
        boolean[] dark = new boolean[colours.length + 1];
        for (int i = 0; i < colours.length; i++) {
            index.put(colours[i], i + 1);
            int c = colours[i];
            pal[i + 1] = new float[]{(c >> 16) & 255, (c >> 8) & 255, c & 255};
            dark[i + 1] = pal[i + 1][0] * .3f + pal[i + 1][1] * .59f + pal[i + 1][2] * .11f <= 70;
        }
        int[] lab = new int[gw * gh];
        for (int y = 0; y < gh; y++) for (int x = 0; x < gw; x++) lab[y * gw + x] = grid[y][x] >= 0 ? index.get(grid[y][x]) : 0;
        int w2 = gw * 2, h2 = gh * 2;
        int[] l2 = new int[w2 * h2];
        for (int y = 0; y < gh; y++)
            for (int x = 0; x < gw; x++) {  // Scale2x (EPX): corners follow matching neighbours
                int c = lab[y * gw + x];
                int A = lab[Math.max(y - 1, 0) * gw + x], B = lab[y * gw + Math.min(x + 1, gw - 1)];
                int D = lab[Math.min(y + 1, gh - 1) * gw + x], L = lab[y * gw + Math.max(x - 1, 0)];
                int e0 = L == A && L != D && A != B ? A : c, e1 = A == B && A != L && B != D ? B : c;
                int e2 = D == L && D != B && L != A ? L : c, e3 = B == D && B != A && D != L ? D : c;
                int[] q = {e0, e1, e2, e3};
                for (int k = 0; k < 4; k++) {
                    int i = (2 * y + k / 2) * w2 + 2 * x + k % 2;
                    l2[i] = dark[c] || dark[q[k]] ? c : q[k];  // eyes and small dark details stay crisp squares
                }
            }
        boolean[] sol = new boolean[w2 * h2];
        int ymin = h2, ymax = -1;
        for (int i = 0; i < l2.length; i++) if (sol[i] = l2[i] > 0) { ymin = Math.min(ymin, i / w2); ymax = Math.max(ymax, i / w2); }
        int[] out = new int[w2 * h2];
        for (int y = 0; y < h2; y++)
            for (int x = 0; x < w2; x++) {
                int i = y * w2 + x;
                if (!sol[i]) {
                    boolean ring = (y > 0 && sol[i - w2]) || (y < h2 - 1 && sol[i + w2]) || (x > 0 && sol[i - 1]) || (x < w2 - 1 && sol[i + 1]);
                    out[i] = ring ? 0xFF000000 | OUTLINE : 0;
                    continue;
                }
                float[] c = pal[l2[i]].clone();
                if (!dark[l2[i]]) {
                    float t = (float) (y - ymin) / Math.max(1, ymax - ymin), ramp = 0.10f - 0.22f * t;
                    for (int k = 0; k < 3; k++) c[k] = ramp > 0 ? c[k] + (255 - c[k]) * ramp : c[k] * (1 + ramp);
                    boolean openUL = y == 0 || !sol[i - w2] || x == 0 || !sol[i - 1];
                    boolean openDR = y == h2 - 1 || !sol[i + w2] || x == w2 - 1 || !sol[i + 1];
                    boolean nearDR = openDR || y >= h2 - 2 || !sol[i + 2 * w2] || x >= w2 - 2 || !sol[i + 2];
                    boolean hi = openUL && !openDR;
                    for (int k = 0; k < 3; k++) c[k] = hi ? c[k] + (255 - c[k]) * 0.35f : nearDR ? c[k] * 0.72f : c[k];
                }
                out[i] = 0xFF000000 | clip(c[0]) << 16 | clip(c[1]) << 8 | clip(c[2]);
            }
        Bitmap b = Bitmap.createBitmap(out, w2, h2, Bitmap.Config.ARGB_8888);
        return Bitmap.createScaledBitmap(b, gw * u, gh * u, false);  // each sub-pixel = u/2 screen pixels
    }

    private static int clip(float c) { return (int) Math.max(0, Math.min(255, c)); }

    /** A small grid as a picture, cropped, with its corner in pixels (rig._picture). */
    private static Pic picture(int[][] grid, int u, float hangX, float hangY) {
        int r0 = -1, r1 = -1, c0 = Integer.MAX_VALUE, c1 = -1;
        for (int y = 0; y < grid.length; y++)
            for (int x = 0; x < grid[0].length; x++)
                if (grid[y][x] >= 0) {
                    if (r0 < 0) r0 = y;
                    r1 = y;
                    c0 = Math.min(c0, x);
                    c1 = Math.max(c1, x);
                }
        if (r0 < 0) return null;
        int[][] crop = new int[r1 - r0 + 3][c1 - c0 + 3];  // one empty cell around it, for the outline
        for (int[] row : crop) Arrays.fill(row, -1);
        for (int y = r0; y <= r1; y++) for (int x = c0; x <= c1; x++) crop[y - r0 + 1][x - c0 + 1] = grid[y][x];
        return new Pic(render32(crop, u), (c0 - 1) * u, (r0 - 1) * u, hangX, hangY);
    }

    private Pic piece(String name) {
        Pic pic = pics.get(name);
        if (pic == null) {
            String[] rows = ART.get(name);
            int[][] g = new int[rows.length][rows[0].length()];
            for (int y = 0; y < rows.length; y++)
                for (int x = 0; x < rows[y].length(); x++) {
                    char ch = rows[y].charAt(x);
                    g[y][x] = ch == '.' ? -1 : PAL.get(ch);
                }
            pics.put(name, pic = picture(g, u, 0, 0));
        }
        return pic;
    }

    /** The prop as sprites.py draws it for this pose, plus the point it hangs on (in cells). */
    private Pic propPicture(Art art) {
        Pic pic = pics.get(art.key);
        if (pic != null || pics.containsKey(art.key)) return pic;
        if (pics.size() > 250) pics.clear();
        int[][] grid = new int[H][W];
        for (int[] row : grid) Arrays.fill(row, -1);
        int[] b = BODIES.containsKey(art.body) ? BODIES.get(art.body) : BODIES.get("normal");
        int top = b[0], bottom = b[1], left = b[2], right = b[3];
        int ay = top + 3, ey = Math.min(Math.max(top + 2 + art.lookY, top + 1), bottom - 2);
        String[] kinds = ARMS.containsKey(art.arms) ? ARMS.get(art.arms) : ARMS.get("out");
        drawProp(grid, art.prop, art.frame, top, left, right, ay, ey, left + 2 + art.look, right - 2 + art.look, kinds[0], kinds[1]);
        float middle = (left + right + 1) / 2f;
        float hx, hy;
        switch (anchor(art.prop)) {
            case "head": hx = middle; hy = top; break;
            case "face": hx = middle + art.look; hy = ey; break;
            case "chest": hx = middle; hy = ay; break;
            case "lhand": { int[] q = hand(kinds[0], -1, left, ay); hx = q[0]; hy = q[1]; break; }
            default: { int[] q = hand(kinds[1], 1, right, ay); hx = q[0]; hy = q[1]; }
        }
        pic = picture(grid, u, hx, hy);
        pics.put(art.key, pic);
        return pic;
    }

    private static void put(int[][] grid, int x, int y, int colour) {
        if (x + PX >= 0 && x + PX < W && y + PT >= 0 && y + PT < H) grid[y + PT][x + PX] = colour;
    }

    private static void art(int[][] grid, String[] rows, int x0, int y0) {
        for (int j = 0; j < rows.length; j++)
            for (int i = 0; i < rows[j].length(); i++) {
                char ch = rows[j].charAt(i);
                if (ch != '.') put(grid, x0 + i, y0 + j, PAL.get(ch));
            }
    }

    /** sprites._draw_prop, for the props that are pictures (the moving ones are drawn by time in props()). */
    private static void drawProp(int[][] g, String prop, int f, int top, int left, int right, int ay, int ey, int lx, int rx,
                                 String lk, String rk) {
        int cx = Math.floorDiv(left + right, 2);
        Prop pr = PROPS.get(prop);
        if (pr != null) {
            int[] at;
            switch (pr.anchor) {
                case "hand": at = hand(rk, 1, right, ay); break;
                case "lhand": at = hand(lk, -1, left, ay); break;
                case "head": at = new int[]{cx, top}; break;
                default: at = new int[]{cx, ay};
            }
            art(g, pr.frames[f % pr.frames.length], at[0] + pr.dx, at[1] + pr.dy);
            return;
        }
        switch (prop) {
            case "headphones":
                for (int x = left; x <= right; x++) put(g, x, top - 1, 0x3A3F47);
                for (int[] q : new int[][]{{left - 1, top}, {right + 1, top}, {left - 1, top + 1}, {right + 1, top + 1}}) put(g, q[0], q[1], 0x3A3F47);
                for (int y = ey; y <= ey + 1; y++) { put(g, left - 1, y, 0xE0464E); put(g, right + 1, y, 0xE0464E); }
                break;
            case "sunglasses":
                for (int x0 : new int[]{lx - 1, rx - 1}) {
                    for (int x = x0; x < x0 + 3; x++) { put(g, x, ey, EYE); put(g, x, ey + 1, EYE); }
                    put(g, x0, ey, 0xFFFFFF);
                }
                for (int x = lx + 2; x < rx - 1; x++) put(g, x, ey, EYE);
                break;
            case "nightcap":
                art(g, new String[]{"........BW", "......BB..", "...BBBBB..", ".BBBBBBBB.", "WWWWWWWWWW"}, left, top - 4);
                break;
            case "spyglass":  // held to the right eye, pointing out
                art(g, new String[]{"NYYYYC", "NYYYYC"}, rx, ey);
                break;
        }
    }

    private final Matrix mx = new Matrix();
    private final Paint pastePaint = new Paint(Paint.FILTER_BITMAP_FLAG), crisp = new Paint();
    private final Paint string = new Paint();

    private float ax(float x, float y) { return (x + lean * (12 - y) + PX) * u; }
    private float ay(float y) { return (y + PT) * u; }

    /** Blend pic over the picture with its pivot (default: middle) at pixel (x, y). */
    private void paste(Bitmap pic, float x, float y, float size, float angle, float pivX, float pivY, float alpha) {
        if (pic == null || size <= 0.02f || alpha <= 0.01f) return;
        int w = pic.getWidth(), h = pic.getHeight();
        if (Float.isNaN(pivX)) { pivX = w / 2f; pivY = h / 2f; }
        Paint q = alpha < 1 ? pastePaint : null;
        if (Math.abs(size - 1) < 0.004f && Math.abs(angle) < 0.2f) {  // as it is: stays perfectly crisp
            float x0 = Math.round(x - pivX), y0 = Math.round(y - pivY);
            crisp.setAlpha(Math.round(255 * alpha));
            cv.drawBitmap(pic, x0, y0, crisp);
            extent.union(x0, y0, x0 + w, y0 + h);
        } else {
            mx.reset();
            mx.postTranslate(-pivX, -pivY);
            mx.postScale(size, size);
            mx.postRotate(angle);
            mx.postTranslate(x, y);
            pastePaint.setAlpha(Math.round(255 * alpha));
            cv.drawBitmap(pic, mx, pastePaint);
            float reach = (float) Math.hypot(Math.max(pivX, w - pivX), Math.max(pivY, h - pivY)) * size + 2;
            extent.union(x - reach, y - reach, x + reach, y + reach);
        }
    }

    /** A piece with its middle at (x, y) cells, or held at grip (a point inside it, in cells). */
    private void put(String name, float x, float y, float scale, float angle, float[] grip, float alpha) {
        Pic pic = piece(name);
        if (pic == null) return;
        float size = Math.max(0f, propSize);
        paste(pic.bmp, ax(x, y), ay(y), scale * size, angle, grip == null ? Float.NaN : (grip[0] + 1) * u,
                grip == null ? 0 : (grip[1] + 1) * u, alpha);
    }

    private void put(String name, float x, float y, float scale) { put(name, x, y, scale, 0, null, 1); }

    private void string(float[][] pts, char colour) {
        string.setStyle(Paint.Style.STROKE);
        string.setAntiAlias(false);
        string.setColor(0xFF000000 | PAL.get(colour));
        string.setStrokeWidth(Math.max(1, u / 4));
        for (int i = 0; i + 1 < pts.length; i++) {
            float xa = ax(pts[i][0], pts[i][1]), ya = ay(pts[i][1]), xb = ax(pts[i + 1][0], pts[i + 1][1]), yb = ay(pts[i + 1][1]);
            cv.drawLine(xa, ya, xb, yb, string);
            extent.union(Math.min(xa, xb) - 1, Math.min(ya, yb) - 1, Math.max(xa, xb) + 1, Math.max(ya, yb) + 1);
        }
    }

    private void props() {
        float left = p[LEFT], right = p[RIGHT];
        float aY = top + 3, size = Math.max(0f, propSize), t = propT;
        float hx = right - 1 + p[RARM + AX], hy = aY + p[RARM + AY] + .7f * swing;  // the cell the right hand is in
        switch (prop) {
            case "yoyo": {
                float drop = 1.2f + 1.6f * (1 - (float) Math.cos(2 * Math.PI * t));
                string(new float[][]{{hx + .5f, hy + .5f}, {hx + .5f, hy + drop}}, 'K');
                put("yoyo", hx + .5f, hy + drop + 1, 1, t * 720, null, 1);
                return;
            }
            case "plane": {
                float k = t * 5;
                put("plane", hx + 2.5f + 3 * k, hy + .5f - 2 * k, 1 - smooth((k - 2) / 2), -20 * smooth(k), null, 1);
                return;
            }
            case "bubbles":
                put("wand", hx + .5f, hy - 1, 1);
                for (int i = 0; i < 4; i++) {
                    float n = t * .45f + i / 4f;
                    if (n >= 1 || i == 0) {  // the first ones appear one by one
                        float age = n % 1f;
                        put("bubble", hx + 1 + new int[]{2, 6, 3, 8}[i] * age + .7f * (float) Math.sin(t * 2.5f + i * 2),
                                hy - 2.5f - 8 * age, smooth(age * 5) * (.6f + .15f * i), 0, null, 1 - smooth((age - .85f) / .15f));
                    }
                }
                return;
            case "kite": {
                float kx = hx + 5.5f + .9f * (float) Math.sin(t * 1.5f), ky = -4 + .7f * (float) Math.sin(t * 2.3f);
                float x = hx + .5f, y = hy - .5f;
                float[][] pts = new float[9][];
                for (int i = 0; i < 9; i++) {
                    float q = i / 8f;
                    pts[i] = new float[]{x + (kx - x) * q, y + (ky - y) * q + 1.6f * (float) Math.sin(Math.PI * q)};
                }
                string(pts, 'S');
                put("kite", kx, ky, 1, 9 * (float) Math.sin(t * 1.5f + .6f), new float[]{2.5f, 2.5f}, 1);
                return;
            }
            case "watering": {
                for (int i = 0; i < 3; i++) {
                    float age = (t * 1.8f + i / 3f) % 1f;
                    put("drop", hx + 6.8f + .7f * age, hy + 1 + (11 - hy) * age * age, .55f * smooth(age * 6));
                }
                float grow = Math.min(4f, .6f + t * .75f), sway = .25f * (float) Math.sin(t * 2);
                string(new float[][]{{hx + 7.5f, 12}, {hx + 7.5f + sway / 2, 12 - grow / 2}, {hx + 7.5f + sway, 12 - grow}}, 'g');
                put("flower", hx + 7.5f + sway, 12 - grow, smooth((grow - 2) / 1.5f));
                put("can", hx + 2.5f, hy + 1, 1, 6 + 4 * (float) Math.sin(t * 3), null, 1);
                return;
            }
            case "bat": {
                float q = (t * 2.5f) % 3;  // wait for the ball, swing, follow through
                float angle = -90 + 110 * smooth((q - .75f) / .35f) - 110 * smooth((q - 2.4f) / .6f);
                put("bat", hx + .5f, hy + .5f, 1, angle, new float[]{1, 1}, 1);
                if (q < 1) put("ball", hx + 13 - 8 * q, hy + 1.5f - 1.5f * (float) Math.sin(Math.PI * q), .9f * smooth(q * 5));
                else if (q < 2.4f) put("ball", hx + 5 + 7 * (q - 1), hy + 1.5f - 11 * (q - 1), .9f * (1 - smooth((q - 1.7f) / .6f)));
                return;
            }
        }
        Pic now = propPicture(artNow);
        if (now == null) return;
        float middle = (left + right) / 2, x, y;
        switch (anchor(prop)) {
            case "head": x = middle; y = top; break;
            case "face": x = middle + p[LOOK]; y = top + p[EY]; break;
            case "chest": x = middle; y = aY; break;
            case "lhand": x = left + p[LARM + AX]; y = aY + p[LARM + AY]; break;
            default: x = hx; y = hy;
        }
        float fade = artOld != null ? artFade : 1;
        if (fade < 1) {  // one drawing melts into the next
            Pic old = propPicture(new Art(artOld.prop, artOld.frame, artNow.body, artNow.arms, artNow.look, artNow.lookY));
            if (old != null)
                paste(old.bmp, ax(x, y), ay(y), size, 0, (old.hangX + PX) * u - old.x, (old.hangY + PT) * u - old.y, 1 - fade);
        }
        paste(now.bmp, ax(x, y), ay(y), size, 0, (now.hangX + PX) * u - now.x, (now.hangY + PT) * u - now.y, fade);
        if (prop.equals("headphones"))  // music notes floating off
            for (int i = 0; i < 2; i++) {
                float age = (t * .7f + i / 2f) % 1f;
                float side = i == 1 ? right + 2.5f + 1.5f * age : left - 2.5f - 1.5f * age;
                put("note", side + .6f * (float) Math.sin(t * 3 + i * 3), top - .5f - 5 * age, .75f * smooth(age * 5),
                        10 * (float) Math.sin(t * 4 + i), null, 1 - smooth((age - .7f) / .3f));
            }
    }

    /** Every prop name she knows, for checks. */
    static List<String> propNames() {
        ArrayList<String> out = new ArrayList<>(PROPS.keySet());
        out.addAll(Arrays.asList("headphones", "sunglasses", "nightcap", "spyglass"));
        out.addAll(MOVING);
        return out;
    }
}
