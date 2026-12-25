package ai.juniper.app;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Random;

/** What Juniper does, decided the way the PC mascot decides it (claude_voice/app.py: _render, _pose, _choose,
 *  _ground, _air, _land): she walks, sits, hums, plays with her props, naps when it's late, is picked up and
 *  thrown, and talks, thinks and listens along with the app. Each step() names a pose; the Rig animates it.
 *  Positions are screen pixels: x = the middle of her feet, y = the line she stands on. */
final class Critter {
    final Rig rig = new Rig();
    private final Rig.Pose f = new Rig.Pose();
    private final Random rnd = new Random();

    float x, y, vx, vy;
    float S = 6, sf = 1.2f;  // pixels per cell, and the PC's size factor (scale / 5)
    String mode = "ground";  // ground, crouch, air, held
    String astate = "idle";  // idle, speaking, thinking, listening
    boolean wander = true, props = true;  // props: she may pull things out (off where there's no room for them)
    final boolean stage;  // in the app: no walking about, but her moods, poses and talking go on

    private String activity = "idle", fidget = "", speakMouth = "", idleExpr = "";
    private double actStart, actUntil, landT = -9, startleUntil, dizzyUntil, annoyedUntil, happyUntil, blushUntil,
            blinkAt, blinkUntil, glanceUntil, fidgetAt, fidgetUntil, mouthAt, tripAt, crouchT, thinkAt, lastEvent;
    private int facing = 1, look, lookY, hopsLeft;
    private float walkV, targetX, walked, k = 1, dt, lo, hi = 1e6f, ground;
    private float[] launch = {0, 0};
    private float dragVx, dragVy, heldX, heldY;
    // the edges of the screen (the app she's over fills it): walls left and right, the status bar above
    private float ceiling = -1e6f, skidV, impact, climbTo;
    private int wallSide, bounces;
    private boolean edgeClimb, toCeiling;
    private double bumpT = -9, bonkT = -9, wallUntil, hangUntil;
    private final ArrayList<Double> throwsAt = new ArrayList<>();
    private final ArrayDeque<String> recent = new ArrayDeque<>();
    private String shownState = "idle";

    Critter(boolean stage) { this.stage = stage; }

    void size(float pixelsPerCell) {
        S = pixelsPerCell;
        sf = S / 5;
    }

    /** Something happened with her (a tap, the app, the screen came on): she's not alone. */
    void poke(double now) { lastEvent = now; }

    private float g() { return 0.9f * sf; }

    private float half() { return 5 * S; }

    /** Feet line when her head touches the top edge, and when her raised hands hold it. */
    private float headY() { return ceiling + 9.5f * S; }

    private float hangY() { return ceiling + 13 * S; }

    // -- the main step ---------------------------------------------------------------------------------
    void step(double now, float seconds, float screenW, float groundY) { step(now, seconds, screenW, groundY, -1e6f); }

    void step(double now, float seconds, float screenW, float groundY, float top) {
        dt = Math.max(0.001f, Math.min(seconds, 0.1f));
        k = dt * 30;  // how many 1/30 s this frame lasts
        ground = groundY;
        ceiling = top;
        lo = half();
        hi = Math.max(lo, screenW - half());
        walked = 0;
        if (lastEvent == 0) lastEvent = now;  // just started: someone is looking
        if (!astate.equals(shownState)) {
            if (astate.equals("thinking")) thinkAt = now;
            shownState = astate;
            lastEvent = now;
        }
        switch (mode) {
            case "held": {  // how fast she's being swung around, for throwing
                float keep = (float) Math.pow(0.6, k);
                dragVx = keep * dragVx + (1 - keep) * (x - heldX) / k;
                dragVy = keep * dragVy + (1 - keep) * (y - heldY) / k;
                heldX = x;
                heldY = y;
                break;
            }
            case "crouch":  // anticipation before a jump
                if (now - crouchT >= 0.13) { mode = "air"; vx = launch[0]; vy = launch[1]; }
                break;
            case "air":
                air(now);
                break;
            case "wall":
                wall(now);
                break;
            case "hang":
                hang(now);
                break;
            default:
                ground(now);
        }
        render(now);
    }

    // -- touch -------------------------------------------------------------------------------------------
    void grab(double now) {
        poke(now);
        if (!mode.equals("held")) { dragVx = dragVy = 0; heldX = x; heldY = y; }
        mode = "held";
        edgeClimb = false;
        skidV = 0;
    }

    void release(double now) { release(now, Float.NaN, Float.NaN); }

    /** Let go. fingerVx/Vy: how fast the finger was moving (pixels a second), the truest throw there is. */
    void release(double now, float fingerVx, float fingerVy) {
        poke(now);
        if (!mode.equals("held")) return;
        float tx = Float.isNaN(fingerVx) ? dragVx : fingerVx / 30, ty = Float.isNaN(fingerVy) ? dragVy : fingerVy / 30;
        float lim = 30 * sf;
        vx = Math.max(-lim, Math.min(lim, tx));
        vy = Math.max(-lim, Math.min(lim, ty));
        dragVx = vx;
        if (Math.hypot(vx, vy) > 6 * sf) {  // a throw, not just being put down
            throwsAt.removeIf(t -> now - t >= 40);
            throwsAt.add(now);
        }
        bounces = 0;
        impact = 0;
        mode = "air";
    }

    void tapped(double now) {
        poke(now);
        happyUntil = now + 1.5;
        blushUntil = now + 2;
        hop(6, now);
    }

    // -- moving about ------------------------------------------------------------------------------------
    private void setActivity(String name, double seconds, double now) {
        activity = name;
        actStart = now;
        actUntil = now + seconds;
    }

    private void hop(float strength, double now) {
        if (stage || !mode.equals("ground")) return;
        mode = "crouch";
        crouchT = now;
        launch = new float[]{0, -strength * sf};
        bounces = 0;
        impact = 0;
    }

    private void air(double now) {
        float drag = (float) Math.pow(0.992, k);  // a little air resistance: long throws curve down, not float
        vx *= drag;
        x += vx * k;
        y += vy * k + g() * k * k / 2;  // exact, so a jump lands the same at any frame rate
        vy = Math.min(vy + g() * k, 28 * sf);  // falling speed tops out, even from the top of a tall phone
        if (x < lo || x > hi) hitWall(x < lo ? -1 : 1, now);
        if (vy < 0 && y < headY()) {  // head against the top of the screen
            y = headY();
            if (-vy > 9 * sf) { bonkT = now; impact = Math.max(impact, -vy); }
            vy = -vy * 0.3f;
        }
        if (vy > 0 && y >= ground) land(now);
    }

    /** She hits the left (-1) or right (1) edge. Hard: she splats and clings a moment; soft: a bump. */
    private void hitWall(int side, double now) {
        x = side < 0 ? lo : hi;
        float speed = Math.abs(vx);
        if (!stage && speed > 11 * sf && y < ground - 6 * S) {
            mode = "wall";
            wallSide = side;
            wallUntil = now + 0.7;
            edgeClimb = false;
            impact = Math.max(impact, speed);
            vx = 0;
            vy = Math.min(vy, 0) * 0.2f;
            bumpT = now;
            return;
        }
        if (speed > 4 * sf) bumpT = now;
        vx = -vx * 0.45f;
    }

    /** Against a side edge: splatted (sliding down, then pushing off) or climbing it on purpose. */
    private void wall(double now) {
        x = wallSide < 0 ? lo : hi;
        facing = wallSide;
        if (edgeClimb) {
            if (!astate.equals("idle")) { leap(-wallSide, now); return; }  // she's needed: down she comes
            float top = toCeiling ? hangY() : climbTo;
            if (y > top) { y = Math.max(top, y - 4 * sf * k); walked = 4 * sf * k; return; }
            if (toCeiling) {  // reached the top edge: hold on to it and shuffle along under it
                mode = "hang";
                hangUntil = now + uniform(2.5, 5);
                facing = -wallSide;
                return;
            }
            if (wallUntil == 0) wallUntil = now + uniform(0.8, 2);  // a look round from up here
            else if (now > wallUntil) leap(-wallSide, now);
            return;
        }
        if (now < wallUntil) { y = Math.min(ground, y + 0.4f * sf * k); return; }  // slowly peeling off
        leap(-wallSide, now);
    }

    private void leap(int dir, double now) {
        mode = "air";
        vx = dir * (float) uniform(2.5, 4.5) * sf;
        vy = -(float) uniform(3, 6) * sf;
        bounces = 0;
        impact = 0;
        facing = dir;
        edgeClimb = false;
    }

    /** Hanging from the top edge by her hands, going along it hand over hand, then dropping. */
    private void hang(double now) {
        y = hangY();
        float step = facing * 0.9f * sf * k;
        if (x + step < lo || x + step > hi) facing = -facing;
        else { x += step; walked = step; }
        if (now > hangUntil || !astate.equals("idle")) {  // let go
            mode = "air";
            vx = facing * 0.5f * sf;
            vy = 0;
            bounces = 0;
            impact = 0;
        }
    }

    private void land(double now) {
        impact = Math.max(impact, vy);
        // a hard landing bounces a little before she settles
        if (!stage && vy > 9 * sf && bounces < 2 && !activity.equals("bounce")) {
            bounces++;
            y = ground;
            vy = -vy * (bounces == 1 ? 0.32f : 0.2f);
            vx *= 0.7f;
            landT = now;
            return;
        }
        boolean hard = impact > 14 * sf || now - bonkT < 1.5;
        mode = "ground";
        skidV = Math.abs(vx) > 1.5f * sf ? vx * 0.8f : 0;  // carried on along the floor
        vx = vy = 0;
        y = ground;
        landT = now;
        if (hard) startleUntil = now + 0.6;
        if (activity.equals("bounce") && hopsLeft > 0) return;
        boolean thrown = false;
        for (double t : throwsAt) if (now - t < 5) thrown = true;  // a wall stop makes a throw take longer
        if (thrown && (hard || Math.abs(dragVx) > 12 * sf)) {
            throwsAt.removeIf(t -> now - t >= 40);
            if (throwsAt.size() >= 3) {  // that's enough now
                throwsAt.clear();
                annoyedUntil = now + 4;
                setActivity("sulk", 4, now);
            } else {
                dizzyUntil = now + 2.2;
                setActivity("dizzy", 2.2, now);
            }
            return;
        }
        setActivity("idle", uniform(0.8, 2), now);
    }

    private void ground(double now) {
        if (!stage) {
            y = ground;
            if (skidV != 0) {  // sliding to a stop after a throw
                x += skidV * k;
                skidV *= (float) Math.pow(0.8, k);
                if (x < lo || x > hi) { bumpT = now; skidV = 0; }
                if (Math.abs(skidV) < 0.3f * sf) skidV = 0;
            }
            x = Math.min(Math.max(x, lo), hi);
        }
        if (!astate.equals("idle")) return;
        if (activity.equals("climb") && !stage && edgeClimb) {  // walking to the edge she means to climb
            float tx = wallSide < 0 ? lo : hi, d = tx - x;
            if (Math.abs(d) < 1) {
                mode = "wall";
                wallUntil = 0;
                return;
            }
            float want = Math.signum(d) * Math.min(2.2f * sf, Math.max(0.6f * sf, Math.abs(d) * 0.12f));
            walkV += (want - walkV) * (1 - (float) Math.pow(0.8, k));
            walked = Math.signum(walkV) * Math.min(Math.abs(d), Math.abs(walkV) * k);
            x += walked;
            facing = d > 0 ? 1 : -1;
            return;
        }
        if (activity.equals("bounce") && hopsLeft > 0 && now - landT > 0.12) {
            hopsLeft--;
            hop(5, now);
            return;
        }
        if (now >= actUntil) choose(now);
        if (activity.equals("walk") && !stage) {
            float tx = Math.min(Math.max(targetX, lo), hi), d = tx - x;
            if (tripAt > 0 && now > tripAt) {  // whoops
                tripAt = 0;
                setActivity("trip", 2.4, now);
                return;
            }
            if (Math.abs(d) < 3 * sf) setActivity("idle", uniform(1.5, 4), now);
            else {  // speeds up, then slows down before it gets there
                float speed = 2.2f * sf;
                float want = Math.signum(d) * Math.min(speed, Math.max(0.6f * sf, Math.abs(d) * 0.12f));
                walkV += (want - walkV) * (1 - (float) Math.pow(0.8, k));
                walked = Math.signum(walkV) * Math.min(Math.abs(d), Math.abs(walkV) * k);
                x += walked;
                facing = d > 0 ? 1 : -1;
            }
        } else walkV = 0;
    }

    private double uniform(double a, double b) { return a + rnd.nextDouble() * (b - a); }

    /** Lower late at night: more yawns and naps, fewer acrobatics. */
    private static float energy() {
        int hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY);
        return hour >= 1 && hour < 6 ? 0.3f : hour >= 23 || hour < 1 ? 0.6f : 1.0f;
    }

    private static final String[] PROP_ACTS = {"chai", "icecream", "balloon", "bubbles", "yoyo", "cricket", "plane", "kite",
            "watering", "guitar", "camera", "umbrella"};

    private void choose(double now) {
        float energy = energy();
        if (now - lastEvent > 150 / energy && rnd.nextFloat() < 0.5f * (1.4f - energy)) {
            if (!activity.equals("yawn") && rnd.nextFloat() < 0.6f) setActivity("yawn", 1.6, now);
            else setActivity("sleep", 90, now);
            return;
        }
        LinkedHashMap<String, Float> options = new LinkedHashMap<>();
        options.put("idle", 3f);
        options.put("walk", 3f);
        options.put("sit", 1.2f);
        options.put("lookaround", 2.2f);
        options.put("tap", 1f);
        options.put("stretch", 0.6f);
        options.put("hum", 1f);
        options.put("bounce", 0.9f * energy);
        options.put("spin", 0.5f * energy);
        options.put("sneeze", 0.15f);
        options.put("exercise", 0.3f * energy);
        options.put("daydream", 0.6f);
        options.put("lie", 0.2f);
        options.put("celebrate", 0.15f * energy);
        options.put("yawn", 0.2f + (1 - energy));
        options.put("express", 2.5f);
        options.put("dance", 0.5f * energy);
        if (ceiling > -1e5f) options.put("climb", 0.6f * energy);  // over other apps: up the side of the screen
        int hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY);
        float[] w = {hour >= 6 && hour < 11 || hour >= 16 && hour < 19 ? 1.2f : 0.5f, 0.5f, 0.5f * energy, 0.6f, 0.6f * energy,
                0.7f * energy, 0.5f, 0.5f * energy, 0.4f, 0.6f, 0.35f, 0.3f};
        for (int i = 0; i < PROP_ACTS.length; i++) options.put(PROP_ACTS[i], w[i]);
        if (stage || !wander) {  // she stays where she is
            options.remove("walk");
            options.remove("bounce");
            options.remove("climb");
            if (!wander) options.put("sleep", 1.5f);  // and naps
        }
        if (!props) {
            for (String a : PROP_ACTS) options.remove(a);
            options.remove("celebrate");
        }
        for (String act : recent)  // not the same things over and over
            if (options.containsKey(act) && !act.equals("idle")) options.put(act, options.get(act) * 0.25f);
        float total = 0;
        for (float v : options.values()) total += v;
        float r = rnd.nextFloat() * total;
        String choice = "idle";
        for (Map.Entry<String, Float> e : options.entrySet()) {
            r -= e.getValue();
            if (r <= 0) { choice = e.getKey(); break; }
        }
        recent.addLast(choice);
        while (recent.size() > 4) recent.removeFirst();
        if (choice.equals("walk")) {
            targetX = (float) uniform(lo, hi);
            if (rnd.nextFloat() < 0.06f && Math.abs(targetX - x) > 80 * sf) tripAt = now + uniform(0.4, 1.2);
        }
        if (choice.equals("express")) {
            idleExpr = IDLE_EXPRESSIONS[rnd.nextInt(IDLE_EXPRESSIONS.length)];
            setActivity("express", EXPRESSIONS.get(idleExpr).duration, now);
            return;
        }
        if (choice.equals("bounce")) hopsLeft = 3;
        if (choice.equals("climb")) {
            wallSide = x < (lo + hi) / 2 ? -1 : 1;  // the nearer side
            edgeClimb = true;
            toCeiling = rnd.nextFloat() < 0.4f && hangY() < ground - 20 * S;
            climbTo = ground - (float) uniform(0.25, 0.55) * Math.max(0, ground - hangY());
            setActivity("climb", 60, now);
            return;
        }
        double secs;
        switch (choice) {
            case "idle": secs = uniform(2, 5); break;
            case "walk": secs = 8; break;
            case "sit": secs = uniform(4, 9); break;
            case "lookaround": secs = 2.4; break;
            case "tap": secs = 2; break;
            case "stretch": secs = 1.4; break;
            case "yawn": secs = 1.6; break;
            case "hum": secs = 5; break;
            case "bounce": secs = 2.5; break;
            case "spin": secs = 1.4; break;
            case "sneeze": secs = 2.0; break;
            case "exercise": secs = 4.2; break;
            case "daydream": secs = uniform(6, 10); break;
            case "lie": secs = uniform(6, 14); break;
            case "celebrate": secs = 2; break;
            case "dance": secs = uniform(4, 7); break;
            case "sleep": secs = uniform(30, 90); break;
            case "chai": secs = uniform(8, 14); break;
            case "plane": secs = 1.6; break;
            case "kite": secs = uniform(7, 12); break;
            case "watering": secs = 6.5; break;
            case "camera": secs = 3; break;
            case "yoyo": secs = uniform(4, 7); break;
            case "bubbles": case "cricket": case "umbrella": secs = uniform(5, 8); break;
            default: secs = uniform(6, 10);  // icecream, balloon, guitar
        }
        setActivity(choice, secs, now);
    }

    // -- the pose ----------------------------------------------------------------------------------------
    private void render(double now) {
        Rig.Pose f = this.f;
        f.eyes = "open"; f.look = 0; f.mouth = ""; f.arms = "out"; f.legs = "stand"; f.bob = 0; f.body = "normal";
        f.lookY = 0; f.prop = ""; f.pframe = 0; f.tilt = 0; f.blush = false;
        double at = now - actStart;
        float breathe = 0.5f - 0.5f * (float) Math.cos(now * 2 * Math.PI / 3.2);  // slow breathing
        if (now > glanceUntil) {  // a glance around now and then
            glanceUntil = now + uniform(1.5, 4);
            int[][] choices = {{0, 0}, {0, 0}, {-1, 0}, {1, 0}, {0, -1}};
            int[] c = choices[rnd.nextInt(choices.length)];
            look = c[0];
            lookY = c[1];
        }
        f.look = look;
        f.lookY = lookY;
        if (mode.equals("held")) {
            f.eyes = "wide";
            f.arms = (int) (now * 6) % 2 == 0 ? "up" : "shrug";
            f.legs = (int) (now * 4) % 2 == 0 ? "dangle" : "jump";
            f.look = 0;
            f.mouth = Math.abs(dragVx) > 8 ? "open" : "small";
        } else if (mode.equals("wall")) {
            f.look = wallSide; f.lookY = 0;
            if (!edgeClimb) {  // splat
                double on = now - bumpT;
                f.body = on < 0.25 ? "squash" : "normal"; f.arms = "up"; f.legs = "dangle";
                f.eyes = on < 0.45 ? "x" : "wide"; f.mouth = "wobble";
            } else if (walked != 0) {  // hand over hand up the edge
                int beat = (int) (now * 5) % 2;
                f.arms = beat == 0 ? "flail1" : "flail2"; f.legs = beat == 0 ? "walk1" : "walk2"; f.body = "tall";
                f.mouth = "small";
            } else {  // holding on, having a look round
                f.arms = "wave"; f.legs = "dangle"; f.look = -wallSide; f.mouth = "smile"; f.bob = breathe;
            }
        } else if (mode.equals("hang")) {
            f.arms = "up"; f.body = "tall"; f.look = facing; f.mouth = "grin";
            f.legs = walked != 0 && (int) (now * 4) % 2 == 0 ? "jump" : "dangle";
            f.eyes = now > hangUntil - 0.6 ? "wide" : "happy";
        } else if (mode.equals("crouch")) {
            f.body = "squash"; f.arms = "down"; f.bob = 1;
        } else if (mode.equals("air")) {
            int sx = vx > 0 ? 1 : vx < 0 ? -1 : 0;
            if (vy < -2 * sf) { f.body = "tall"; f.arms = "up"; f.legs = "jump"; }
            else { f.arms = vy < 6 * sf ? "up" : "shrug"; f.legs = "dangle"; }
            if (sx != 0) f.look = sx;
            if (vy > 18 * sf) { f.eyes = "wide"; f.mouth = "open"; }
        } else if (now - landT < 0.14) {
            f.body = "squash"; f.bob = 1;
        } else if (skidV != 0) {  // sliding along the floor
            f.arms = "out"; f.legs = "stand"; f.eyes = "wide"; f.mouth = "small"; f.look = skidV > 0 ? 1 : -1;
        } else if (astate.equals("listening")) {  // attentive: eyes on you, head tipped, a small nod now and then
            f.eyes = "wide"; f.look = 0; f.lookY = now % 5 < .35 ? 1 : 0; f.arms = "down"; f.bob = breathe;
            f.tilt = (int) (now / 5) % 2 == 1 ? .11f : -.11f;
        } else if (astate.equals("thinking")) {
            f.bob = breathe;
            double forS = now - thinkAt;  // a closer look when the answer takes a while
            layer(EXPRESSIONS.get(forS > 4.8 ? "analysing" : "thinking"), forS > 4.8 ? forS - 4.8 : forS, now);
        } else if (astate.equals("speaking")) {
            if (now > mouthAt) {
                mouthAt = now + uniform(0.07, 0.16);
                speakMouth = new String[]{"open", "open", "small", "small", ""}[rnd.nextInt(5)];
            }
            int gest = (int) (now / 1.4) % 5;
            f.mouth = speakMouth;
            f.arms = gest != 4 || look != 0 ? new String[]{"out", "wave", "out", "shrug", "point"}[gest] : "out";
            f.look = gest == 4 ? f.look : 0;
            f.lookY = 0;
            f.bob = breathe;
        } else if (activity.equals("walk") && walked != 0) {
            f.look = facing; f.lookY = 0;  // the rig walks by itself
        } else if (activity.equals("sit")) {
            f.legs = "sit"; f.arms = "down"; f.bob = breathe;
        } else if (activity.equals("sleep")) {
            f.legs = "sit"; f.arms = "down"; f.eyes = "closed"; f.bob = breathe; f.look = 0; f.lookY = 1; f.prop = "nightcap";
        } else if (activity.equals("yawn")) {
            f.arms = at < 1.0 ? "up" : "out"; f.eyes = "closed"; f.mouth = "open"; f.body = at < 1.0 ? "tall" : "normal";
        } else if (activity.equals("stretch")) {
            f.arms = "up"; f.body = at > 0.2 && at < 1.1 ? "tall" : "normal"; f.eyes = at < 1.1 ? "closed" : "open"; f.look = 0;
        } else if (activity.equals("lookaround")) {
            f.look = new int[]{-1, -1, 0, 1, 1, 0}[Math.min((int) (at * 2.5), 5)]; f.lookY = 0;
        } else if (activity.equals("tap")) {
            f.legs = (int) (now * 6) % 2 == 0 ? "tap" : "stand"; f.arms = "down"; f.bob = breathe;
        } else if (activity.equals("dance")) {
            int beat = (int) (at * 4);
            f.arms = new String[]{"up", "swing1", "wave2", "swing2", "shrug", "wave"}[beat % 6];
            f.legs = new String[]{"walk1", "jump", "walk2", "tap"}[beat % 4];
            f.bob = beat % 2; f.look = beat / 2 % 2 == 0 ? -1 : 1; f.mouth = "smile"; f.eyes = beat % 8 > 5 ? "happy" : "open";
        } else if (!activity.equals("idle") && !activity.equals("walk")) {
            pose(f, now, at, breathe);
        } else {  // idle, with little fidgets
            f.bob = breathe;
            if (now > fidgetAt) {
                String[] all = {"", "", "", "smile", "lookup", "tapfoot", "armsdown", "shrug", "sway", "blink2", "hips"};
                fidget = all[rnd.nextInt(all.length)];
                fidgetUntil = now + uniform(0.6, 1.6);
                fidgetAt = fidgetUntil + uniform(1.5, 4.5);
            }
            if (now < fidgetUntil)
                switch (fidget) {
                    case "smile": f.mouth = "smile"; break;
                    case "lookup": f.lookY = -1; break;
                    case "tapfoot": f.legs = (int) (now * 6) % 2 == 0 ? "tap" : "stand"; break;
                    case "armsdown": f.arms = "down"; break;
                    case "shrug": f.arms = "shrug"; f.mouth = "small"; break;
                    case "sway": { int s = (int) (now * 2) % 2; f.look = s == 0 ? -1 : 1; f.arms = s == 0 ? "swing1" : "swing2"; break; }
                    case "blink2": f.eyes = (now * 6) % 2 < 1 ? "closed" : "open"; break;
                    case "hips": f.arms = "hips"; break;
                }
        }
        // expressions on top of the pose
        if (mode.equals("ground") && astate.equals("idle") && now < startleUntil) { f.eyes = "wide"; f.mouth = "small"; }
        if (now - bumpT < 0.3 && !mode.equals("wall")) { f.eyes = "closed"; f.mouth = "wobble"; }  // ow, the edge
        if (now - bonkT < 0.5) { f.eyes = "x"; f.mouth = "open"; }  // ow, the top
        if (f.eyes.equals("open") || f.eyes.equals("half")) {
            if (now > blinkAt) {
                blinkUntil = now + 0.12;
                blinkAt = now + uniform(2.5, 6);
                if (rnd.nextFloat() < 0.15f) blinkAt = now + 0.35;  // double blink
            }
            if (now < blinkUntil) f.eyes = "closed";
        }
        if (now < happyUntil && !mode.equals("held")) { f.eyes = "happy"; f.mouth = "smile"; }
        if (now < dizzyUntil && mode.equals("ground")) {
            f.eyes = "x"; f.mouth = "wobble"; f.look = new int[]{-1, 0, 1, 0}[(int) (now * 6) % 4];
        } else if (now < annoyedUntil && mode.equals("ground") && astate.equals("idle")) {
            f.eyes = "angry"; f.arms = "hips"; f.mouth = "frown";
        }
        f.blush = now < blushUntil;
        if (f.legs.equals("sit") && f.body.equals("squash")) f.body = "normal";

        float speed = mode.equals("held") ? dragVx : mode.equals("air") ? vx : mode.equals("ground") ? -skidV * 0.6f : 0;
        float lean = Math.max(-0.25f, Math.min(0.25f, speed * 0.018f / sf)) + f.tilt;
        boolean stepping = walked != 0 && (mode.equals("ground") || mode.equals("hang"));
        if (stepping) lean += walked / k * 0.03f / sf;
        if (mode.equals("wall")) lean += wallSide * 0.1f;  // leaning into the edge
        rig.update(f, dt, stepping ? walked / S : 0, stepping, lean);
    }

    /** The playful idle activities (app._pose and _prop_pose). */
    private void pose(Rig.Pose f, double now, double at, float breathe) {
        switch (activity) {
            case "hum": {
                int beat = (int) (now * 2);
                f.look = beat % 2 == 0 ? -1 : 1; f.bob = beat % 2; f.mouth = beat % 4 < 2 ? "small" : "smile";
                f.eyes = beat % 8 > 5 ? "closed" : "open"; f.arms = beat % 2 == 0 ? "swing1" : "swing2";
                return;
            }
            case "bounce": f.eyes = "happy"; f.mouth = "smile"; f.arms = "up"; return;
            case "spin": {
                int k = (int) (at * 10);
                if (at < 1.0) { f.look = new int[]{-1, 0, 1, 0}[k % 4]; f.arms = k % 2 == 0 ? "out" : "up"; f.eyes = k % 4 == 2 ? "closed" : "open"; }
                else { f.arms = "up"; f.eyes = "happy"; f.mouth = "grin"; }
                return;
            }
            case "sneeze":
                if (at < 1.0) { f.body = "tall"; f.eyes = at < 0.6 ? "half" : "closed"; f.mouth = "small"; f.arms = "down"; f.lookY = -1; }
                else if (at < 1.3) {
                    f.body = "squash"; f.eyes = "closed"; f.mouth = "open"; f.bob = 1;
                    if (!stage) x -= facing * 0.8f * sf * k;
                } else { f.eyes = "half"; f.mouth = "small"; }
                return;
            case "exercise": {
                int k = (int) (at * 2);
                f.body = k % 2 == 0 ? "squash" : "tall"; f.arms = k % 2 == 0 ? "out" : "up";
                f.eyes = k % 2 == 1 ? "closed" : "open"; f.mouth = k % 2 == 1 ? "small" : ""; f.bob = 1 - k % 2;
                return;
            }
            case "daydream":
                f.legs = "sit"; f.arms = "down"; f.eyes = "half"; f.lookY = -1; f.look = (int) (now / 4) % 2 == 1 ? 1 : -1;
                f.mouth = now % 9 < 3 ? "smile" : ""; f.bob = breathe;
                return;
            case "lie":
                f.body = "flat"; f.legs = "none"; f.arms = "down"; f.lookY = -1; f.bob = 0;
                f.eyes = now % 10 > 7 ? "closed" : "open"; f.look = (int) (now / 3) % 2 == 0 ? -1 : 1;
                return;
            case "sigh":
                f.arms = "down"; f.eyes = "half"; f.bob = at > 0.6 && at < 1.8 ? 1 : 0; f.lookY = 1; f.mouth = at < 1 ? "small" : "";
                return;
            case "sulk":
                f.legs = "sit"; f.arms = "hips"; f.eyes = now < annoyedUntil ? "angry" : "sad"; f.mouth = "frown";
                f.look = -facing; f.lookY = 1;
                return;
            case "trip":
                if (at < 0.2) { f.body = "tall"; f.eyes = "wide"; f.arms = "flail1"; f.mouth = "open"; }
                else if (at < 1.4) {
                    f.body = "flat"; f.legs = "none"; f.arms = at < 0.5 ? "flail2" : "down"; f.eyes = at < 0.9 ? "x" : "closed"; f.mouth = "wobble";
                } else { f.eyes = "half"; f.mouth = "small"; f.arms = "down"; f.bob = at < 1.6 ? 1 : 0; }
                return;
            case "dizzy":
                f.eyes = "x"; f.mouth = "wobble"; f.arms = (int) (now * 3) % 2 == 0 ? "flail1" : "flail2"; f.bob = (int) (now * 4) % 2;
                return;
            case "celebrate": {
                int k = (int) (at * 6);
                f.arms = k % 2 == 0 ? "up" : "wave2"; f.eyes = k % 4 < 2 ? "sparkle" : "happy"; f.mouth = "grin"; f.bob = k % 2;
                f.prop = "partyhat"; f.pframe = k % 2;
                return;
            }
            case "express":
                f.bob = breathe;
                layer(EXPRESSIONS.get(idleExpr), at, now);
                return;
        }
        // playing with an item she pulled out (a little poof first)
        if (at < 0.3) {
            f.prop = "poof"; f.pframe = (int) (at * 8) % 2; f.arms = "out"; f.eyes = "wide"; f.mouth = "small";
            return;
        }
        double t = at - 0.3;
        switch (activity) {
            case "chai": {
                boolean sip = now % 4 < 1.2;
                f.prop = "chai"; f.pframe = (int) (now * 2) % 2; f.arms = sip ? "high" : "out";
                f.eyes = sip ? "closed" : now % 4 < 1.8 ? "happy" : "open"; f.mouth = sip ? "" : "smile"; f.bob = breathe;
                break;
            }
            case "icecream": {
                boolean lick = now % 2.5 < 0.6;
                f.prop = "icecream"; f.pframe = (int) (t / 2.5) % 2; f.arms = lick ? "high" : "out";
                f.mouth = lick ? "tongue" : "smile"; f.eyes = lick ? "happy" : "open"; f.bob = breathe;
                break;
            }
            case "balloon":
                f.prop = "balloon"; f.pframe = (int) (now * 1.5) % 2; f.arms = "high"; f.mouth = "smile"; f.lookY = -1; f.bob = breathe;
                break;
            case "bubbles": {
                int q = (int) (t * 2.5) % 4;
                f.prop = "bubbles"; f.pframe = q; f.arms = "high"; f.mouth = q == 0 ? "small" : "smile"; f.look = 1; f.lookY = -1;
                break;
            }
            case "yoyo":
                f.prop = "yoyo"; f.pframe = (int) (t * 4) % 4; f.arms = "low"; f.look = 1; f.lookY = 1; f.mouth = "smile";
                break;
            case "cricket": {
                int q = (int) (t * 2.5) % 3;
                f.prop = "bat"; f.pframe = q; f.arms = q == 0 ? "up" : "out"; f.eyes = q == 0 ? "wide" : "open";
                f.mouth = q == 2 ? "grin" : "small"; f.look = 1; f.legs = q == 1 ? "tap" : "stand";
                break;
            }
            case "plane": {
                int q = Math.min((int) (t * 5), 4);
                if (q < 4) { f.prop = "plane"; f.pframe = q; f.arms = q > 0 ? "out" : "high"; f.look = 1; f.lookY = q > 0 ? -1 : 0; }
                else { f.eyes = "happy"; f.mouth = "smile"; f.look = 1; f.lookY = -1; }
                break;
            }
            case "kite":
                f.prop = "kite"; f.pframe = (int) (now * 1.2) % 4; f.arms = "high"; f.look = 1; f.lookY = -1; f.mouth = "smile"; f.bob = breathe;
                break;
            case "watering": {
                int q = (int) (t * 1.5);
                f.prop = "watering"; f.pframe = q < 7 ? Math.min(q, 7) : 6 + q % 2; f.arms = "out"; f.look = 1; f.lookY = 1;
                f.eyes = q >= 6 ? "happy" : "open"; f.mouth = q >= 6 ? "smile" : "";
                break;
            }
            case "guitar": {
                int beat = (int) (now * 3);
                f.prop = "guitar"; f.pframe = beat % 2; f.arms = beat % 2 == 0 ? "swing1" : "swing2"; f.bob = beat % 2;
                f.eyes = beat % 8 > 5 ? "closed" : "open"; f.mouth = beat % 4 == 0 ? "small" : "smile";
                break;
            }
            case "camera": {
                boolean flash = t > 1.2 && t < 1.45;
                f.prop = "camera"; f.pframe = flash ? 1 : 0; f.arms = "out"; f.mouth = t > 1.45 ? "grin" : "small";
                break;
            }
            case "umbrella":
                f.prop = "umbrella"; f.pframe = (int) (now * 3) % 2; f.arms = "up"; f.mouth = "smile"; f.bob = breathe;
                f.look = (int) now % 2 == 0 ? -1 : 1;
                break;
        }
    }

    // -- expressions: short animations as data (claude_voice/expressions.py) -------------------------------
    private static final class Expr {
        final double duration; final boolean loop; final double[] at; final String[][] steps;
        Expr(double duration, boolean loop, String... steps) {
            this.duration = duration; this.loop = loop;
            at = new double[steps.length];
            this.steps = new String[steps.length][];
            for (int i = 0; i < steps.length; i++) {
                String[] parts = steps[i].split(" ");
                at[i] = Double.parseDouble(parts[0]);
                this.steps[i] = java.util.Arrays.copyOfRange(parts, 1, parts.length);
            }
        }
    }

    private static final HashMap<String, Expr> EXPRESSIONS = new HashMap<>();
    private static final String[] IDLE_EXPRESSIONS = {"inspecting", "pondering", "noticing"};

    static {
        EXPRESSIONS.put("thinking", new Expr(3.2, true, "0 eyes=up look=-1 arms=down tilt=-.06 prop=dots", "1.6 look=1 tilt=.06"));
        EXPRESSIONS.put("analysing", new Expr(3.6, true, "0 eyes=squint look=1 look_y=0 arms=out prop=magnifier tilt=.08",
                "1.3 look_y=1", "2.4 look=-1 look_y=0 tilt=-.04"));
        EXPRESSIONS.put("inspecting", new Expr(4.4, false, "0 eyes=wide look=1 tilt=.14 arms=point", "1.4 eyes=squint look_y=1",
                "2.4 prop=magnifier arms=out", "3.7 prop=none eyes=wide tilt=0"));
        EXPRESSIONS.put("pondering", new Expr(5.0, false, "0 eyes=up look=1 arms=down tilt=.07", "1.8 prop=dots",
                "3.6 prop=none eyes=open look=-1 tilt=-.04 mouth=small", "4.4 mouth=smile look=0 tilt=0"));
        EXPRESSIONS.put("noticing", new Expr(2.6, false, "0 look=-1 eyes=wide tilt=-.1", "1.0 look=1 tilt=.1",
                "1.9 look=0 tilt=0 eyes=open"));
    }

    /** Put an expression's current step over the pose. */
    private void layer(Expr spec, double seconds, double now) {
        if (spec == null) return;
        if (seconds >= spec.duration) {
            if (!spec.loop) return;
            seconds %= spec.duration;
        }
        HashMap<String, String> step = new HashMap<>();
        for (int i = 0; i < spec.at.length && spec.at[i] <= seconds; i++)
            for (String kv : spec.steps[i]) {
                int eq = kv.indexOf('=');
                step.put(kv.substring(0, eq), kv.substring(eq + 1));
            }
        for (Map.Entry<String, String> e : step.entrySet()) {
            String v = e.getValue().equals("none") ? "" : e.getValue();
            switch (e.getKey()) {
                case "eyes": f.eyes = v; break;
                case "mouth": f.mouth = v; break;
                case "arms": f.arms = v; break;
                case "legs": f.legs = v; break;
                case "body": f.body = v; break;
                case "prop":
                    f.prop = v;
                    f.pframe = v.equals("dots") ? Math.min(2, (int) (now * 2.5) % 4) : (int) (now * 3) % 2;
                    break;
                case "look": f.look = Integer.parseInt(v); break;
                case "look_y": f.lookY = Integer.parseInt(v); break;
                case "tilt": f.tilt = Float.parseFloat(v); break;
                case "bob": f.bob = Float.parseFloat(v); break;
            }
        }
    }
}
