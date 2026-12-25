package ai.juniper.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.RectF;
import android.os.Build;
import android.os.IBinder;
import android.view.Choreographer;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.VelocityTracker;
import android.view.ViewConfiguration;
import android.view.WindowManager;

/** Juniper over other apps, the same critter as on the PC: she walks along the bottom of the screen, sits, hums,
 *  plays with her things and naps, at 30 frames a second. Drag her anywhere and let go (she falls, and minds
 *  being thrown about); tap her to open the app. Hide her from the notification or the app; she never starts
 *  by herself, and stops drawing while the screen is off. */
public class MascotService extends Service {
    static volatile boolean running;
    private static volatile String mood = "";

    static void mood(String m) { mood = m == null ? "" : m; }

    static String mood() { return mood; }

    private WindowManager wm;
    private CritterView view;
    private WindowManager.LayoutParams lp;
    private final Critter critter = new Critter(false);
    private float scale = 6;
    private boolean screenOn = true, ticking;
    private BroadcastReceiver screen;
    private final RectF box = new RectF();  // the cells the window shows: her, and whatever she's holding
    private double roomySince;
    private long last;
    private final Rect screenRect = new Rect();
    private long screenAt;

    @Override public IBinder onBind(Intent i) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int id) {
        if (intent != null && "hide".equals(intent.getAction())) {  // your choice sticks: she stays off until you switch her on
            getSharedPreferences("buddy", 0).edit().putBoolean("on", false).apply();
            stopSelf();
            return START_NOT_STICKY;
        }
        startAsForeground();
        critter.wander = intent == null || intent.getBooleanExtra("wander", true);
        float d = getResources().getDisplayMetrics().density;
        float mul = intent == null ? BuddyScreen.DEFAULT_SIZE : intent.getFloatExtra("mul", BuddyScreen.DEFAULT_SIZE);
        // in half pixels, so the rig's picture (drawn at twice this) always shrinks by exactly 2: crisp at any size
        scale = Math.max(2, Math.round(d * mul * 2) / 2f);
        critter.size(scale);
        if (view == null) show();
        else view.scale = scale;
        critter.poke(now());
        running = true;
        return START_NOT_STICKY;
    }

    private void startAsForeground() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("mascot", "Juniper on screen", NotificationManager.IMPORTANCE_MIN));
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent hide = PendingIntent.getService(this, 1, new Intent(this, MascotService.class).setAction("hide"),
                PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(this, "mascot").setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Juniper is on your screen").setContentText("Tap to open JuniperAI")
                .setContentIntent(open).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Hide her", hide).build()).build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(1, n);
    }

    private static double now() { return System.nanoTime() / 1e9; }

    private Rect screenSize() {
        long t = System.nanoTime();
        if (screenRect.isEmpty() || t - screenAt > 1_000_000_000L) {  // turning the phone round changes it
            screenAt = t;
            if (Build.VERSION.SDK_INT >= 30) screenRect.set(wm.getCurrentWindowMetrics().getBounds());
            else {
                android.util.DisplayMetrics m = new android.util.DisplayMetrics();
                wm.getDefaultDisplay().getRealMetrics(m);
                screenRect.set(0, 0, m.widthPixels, m.heightPixels);
            }
        }
        return screenRect;
    }

    /** The top edge she can bump her head on and hang from: just under the status bar. */
    private float ceiling() {
        int id = getResources().getIdentifier("status_bar_height", "dimen", "android");
        return id > 0 ? getResources().getDimensionPixelSize(id) : 24 * getResources().getDisplayMetrics().density;
    }

    /** The line she stands on: above the navigation bar, where she always stood. */
    private float ground() {
        return screenSize().height() - 56 * getResources().getDisplayMetrics().density - 2 * scale;
    }

    private void show() {
        wm = getSystemService(WindowManager.class);
        view = new CritterView(this, critter);
        view.scale = scale;
        lp = new WindowManager.LayoutParams(1, 1, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        critter.x = screenSize().width() * 0.6f;
        critter.y = ground();
        box.set(Rig.PX - 3, Rig.PT, Rig.PX + 21, Rig.FEET + 1);
        view.setOnTouchListener(new android.view.View.OnTouchListener() {
            float sx, sy, gx, gy;
            boolean dragging;
            VelocityTracker vt;
            final int slop = ViewConfiguration.get(MascotService.this).getScaledTouchSlop();

            @Override
            public boolean onTouch(android.view.View v, MotionEvent e) {
                switch (e.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        sx = e.getRawX(); sy = e.getRawY();
                        gx = sx - critter.x; gy = sy - critter.y;
                        dragging = false;
                        if (vt != null) vt.recycle();
                        vt = VelocityTracker.obtain();
                        track(e);
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        if (!dragging && Math.hypot(e.getRawX() - sx, e.getRawY() - sy) > slop) {
                            dragging = true;
                            critter.grab(now());
                        }
                        track(e);
                        if (dragging) {  // she stays on the screen, between its edges
                            float w = screenSize().width(), half = 5 * scale;
                            critter.x = Math.max(half, Math.min(w - half, e.getRawX() - gx));
                            critter.y = Math.max(ceiling() + 13 * scale, Math.min(ground(), e.getRawY() - gy));
                        }
                        return true;
                    case MotionEvent.ACTION_UP:
                    case MotionEvent.ACTION_CANCEL:
                        track(e);
                        if (dragging && vt != null) {
                            vt.computeCurrentVelocity(1000);  // the finger's speed over its last moments
                            critter.release(now(), vt.getXVelocity(), vt.getYVelocity());
                        } else if (dragging) critter.release(now());
                        else if (e.getActionMasked() == MotionEvent.ACTION_UP) {
                            critter.tapped(now());
                            startActivity(new Intent(MascotService.this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                        }
                        dragging = false;
                        if (vt != null) { vt.recycle(); vt = null; }
                        return true;
                }
                return false;
            }

            /** The tracker wants screen positions: the window itself moves under the finger. */
            private void track(MotionEvent e) {
                if (vt == null) return;
                MotionEvent m = MotionEvent.obtain(e);
                m.setLocation(e.getRawX(), e.getRawY());
                vt.addMovement(m);
                m.recycle();
            }
        });
        frame(now(), 1f / CritterView.FPS);
        wm.addView(view, lp);
        screen = new BroadcastReceiver() {
            @Override public void onReceive(Context c, Intent i) {
                screenOn = Intent.ACTION_SCREEN_ON.equals(i.getAction());
                if (screenOn) { critter.poke(now()); start(); }
            }
        };
        IntentFilter f = new IntentFilter(Intent.ACTION_SCREEN_ON);
        f.addAction(Intent.ACTION_SCREEN_OFF);
        registerReceiver(screen, f);
        start();
    }

    // -- 30 frames a second while the screen is on ---------------------------------------------------------
    private final Choreographer.FrameCallback tick = new Choreographer.FrameCallback() {
        @Override public void doFrame(long nanos) {
            if (view == null || !screenOn) { ticking = false; return; }
            Choreographer.getInstance().postFrameCallback(this);
            if (last != 0 && nanos - last < 1_000_000_000L / CritterView.FPS - 4_000_000L) return;
            float dt = last == 0 ? 1f / CritterView.FPS : (nanos - last) / 1e9f;
            last = nanos;
            frame(nanos / 1e9, dt);
        }
    };

    private void start() {
        if (ticking) return;
        ticking = true;
        last = 0;
        Choreographer.getInstance().postFrameCallback(tick);
    }

    private void frame(double now, float dt) {
        critter.astate = CritterView.astate(mood);
        critter.step(now, dt, screenSize().width(), ground(), ceiling());
        boolean drawn = critter.rig.draw(Rig.unitFor(scale));
        if (drawn) fit(now);
        // The window covers only her (and what she holds), so it never gets in the way of your taps. It moves in
        // whole pixels and the picture sits still inside it: moving her is then one move of the window, never a
        // window move plus a redraw that can land a frame apart (that was the shiver).
        float ox = critter.x - (Rig.PX + 9) * scale, oy = critter.y - Rig.FEET * scale;
        int x = Math.round(ox + box.left * scale), y = Math.round(oy + box.top * scale);
        int w = (int) Math.ceil(box.width() * scale) + 1, h = (int) Math.ceil(box.height() * scale) + 1;
        float offX = -box.left * scale, offY = -box.top * scale;
        if (offX != view.offX || offY != view.offY) drawn = true;
        view.offX = offX;
        view.offY = offY;
        if (x != lp.x || y != lp.y || w != lp.width || h != lp.height) {
            lp.x = x; lp.y = y; lp.width = w; lp.height = h;
            if (view.isAttachedToWindow()) wm.updateViewLayout(view, lp);
        }
        if (drawn) view.invalidate();
    }

    /** Grow the window at once when she needs more room; shrink it back a moment after she's put things away. */
    private void fit(double now) {
        RectF e = critter.rig.extent;
        if (e.isEmpty()) return;
        float u = Rig.unitFor(scale);
        RectF need = new RectF((float) Math.floor(e.left / u) - 1, (float) Math.floor(e.top / u) - 1,
                (float) Math.ceil(e.right / u) + 1, (float) Math.ceil(e.bottom / u) + 1);
        if (!box.contains(need)) {  // a little spare room each time, so it changes rarely
            need.inset(-1, -1);
            box.union(need);
            roomySince = now;
        } else if (box.width() - need.width() > 5 || box.height() - need.height() > 5) {
            if (now - roomySince > 3) { need.inset(-1, -1); box.set(need); roomySince = now; }
        } else roomySince = now;
    }

    @Override
    public void onDestroy() {
        running = false;
        ticking = false;
        Choreographer.getInstance().removeFrameCallback(tick);
        if (screen != null) unregisterReceiver(screen);
        if (view != null && view.isAttachedToWindow()) wm.removeView(view);
        view = null;
        super.onDestroy();
    }
}
