package ai.juniper.app;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.Choreographer;
import android.view.View;

/** Juniper drawn by the rig, 30 frames a second. In the app (stage) she stays put inside the view and runs her
 *  own clock while she can be seen; over other apps MascotService moves her and calls frame() itself. */
final class CritterView extends View {
    static final int FPS = 30;

    final Critter critter;
    float scale = 6;  // screen pixels per cell
    float offX, offY;  // where the picture's top-left corner goes, in view pixels
    private final RectF box;  // the cells a stage view shows
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final RectF dst = new RectF();
    private boolean ticking;
    private long last;

    /** A stage view showing the cells in box (x0, y0, x1, y1 of the rig's grid). */
    CritterView(Context c, float x0, float y0, float x1, float y1, boolean props) {
        super(c);
        critter = new Critter(true);
        critter.props = props;
        box = new RectF(x0, y0, x1, y1);
    }

    /** A view moved about by someone else (the overlay). */
    CritterView(Context c, Critter critter) {
        super(c);
        this.critter = critter;
        box = null;
    }

    static String astate(String mood) {
        switch (mood) {
            case "talk": return "speaking";
            case "think": return "thinking";
            case "listen": return "listening";
            default: return "idle";
        }
    }

    /** One frame: move her on, repaint if she looks different. */
    boolean frame(double now, float dt) {
        critter.astate = astate(MascotService.mood());
        critter.step(now, dt, 1e6f, 0);
        if (critter.rig.draw(Rig.unitFor(scale))) { invalidate(); return true; }
        return false;
    }

    @Override protected void onSizeChanged(int w, int h, int ow, int oh) {
        if (box == null) return;
        scale = Math.min(w / box.width(), h / box.height());
        critter.size(scale);
        offX = (w - box.width() * scale) / 2 - box.left * scale;
        offY = (h - box.height() * scale) / 2 - box.top * scale;
    }

    @Override protected void onDraw(Canvas c) {
        Bitmap pic = critter.rig.picture();
        if (pic == null) return;
        dst.set(offX, offY, offX + Rig.W * scale, offY + Rig.H * scale);
        c.drawBitmap(pic, null, dst, paint);
    }

    // -- the stage's own clock: only while she can be seen ----------------------------------------------
    private final Choreographer.FrameCallback tick = new Choreographer.FrameCallback() {
        @Override public void doFrame(long nanos) {
            if (!ticking) return;
            Choreographer.getInstance().postFrameCallback(this);
            if (last != 0 && nanos - last < 1_000_000_000L / FPS - 4_000_000L) return;  // 30 a second, on any screen
            float dt = last == 0 ? 1f / FPS : (nanos - last) / 1e9f;
            last = nanos;
            frame(nanos / 1e9, dt);
        }
    };

    @Override public void onVisibilityAggregated(boolean visible) {
        super.onVisibilityAggregated(visible);
        if (box == null || visible == ticking) return;
        ticking = visible;
        last = 0;
        if (visible) Choreographer.getInstance().postFrameCallback(tick);
        else Choreographer.getInstance().removeFrameCallback(tick);
    }

    @Override protected void onDetachedFromWindow() {
        ticking = false;
        Choreographer.getInstance().removeFrameCallback(tick);
        super.onDetachedFromWindow();
    }

    /** She was tapped in the app. */
    void tapped() { critter.tapped(System.nanoTime() / 1e9); }
}
