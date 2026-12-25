package ai.juniper.app;

import android.Manifest;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.view.Gravity;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;

import static ai.juniper.app.Ui.*;

/** Juniper on your screen: on/off, size, wander. She walks over other apps only while this is on. */
final class BuddyScreen extends ScrollView {
    /** Her size over other apps: screen pixels per cell, per dp. The old Small / Medium / Large were 1.6, 2.4, 3.2. */
    static final float DEFAULT_SIZE = 2.4f, MIN_SIZE = 1.2f, MAX_SIZE = 4.8f;
    private final MainActivity app;
    private final SharedPreferences prefs;
    private final Switch on, wander;
    private final LinearLayout needPerm;
    private final CritterView big;

    BuddyScreen(MainActivity a) {
        super(a);
        app = a;
        prefs = a.getSharedPreferences("buddy", 0);
        LinearLayout col = vbox(a);
        int p = dp(a, 14);
        col.setPadding(p, p, p, p);
        addView(col);

        big = new CritterView(a, Rig.PX - 4, Rig.PT - 7, Rig.PX + 22, Rig.FEET + .5f, true);
        big.setOnClickListener(v -> big.tapped());
        LinearLayout stage = vbox(a);
        stage.setGravity(Gravity.CENTER);
        stage.setPadding(0, dp(a, 18), 0, dp(a, 22));
        stage.addView(big, new LinearLayout.LayoutParams(dp(a, 250), dp(a, 180)));
        col.addView(stage);

        LinearLayout c1 = card(a, null);
        on = new Switch(a);
        c1.addView(switchRow("Walk over other apps", "She strolls along the bottom of your screen. Drag her around; tap her to come back here.", on));
        needPerm = vbox(a);
        needPerm.setBackground(round(CARD2, dp(a, 12)));
        needPerm.setPadding(dp(a, 12), dp(a, 10), dp(a, 12), dp(a, 12));
        needPerm.addView(text(a, "Android needs your OK for \u201cDisplay over other apps\u201d. Turn it on for JuniperAI, then come back.", 13.5f, TEXT, false));
        Button grant = button(a, "Open the setting", true);
        grant.setOnClickListener(v -> app.startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:" + app.getPackageName()))));
        needPerm.addView(grant, gap(a, -2, -2, 8, 0));
        c1.addView(needPerm, gap(a, -1, -2, 8, 0));
        col.addView(c1);

        LinearLayout c2 = card(a, "Size");
        Slider size = new Slider(a, "Her size", MIN_SIZE, MAX_SIZE, 0.1f,
                v -> Math.round(v / DEFAULT_SIZE * 100) + "%", (v, byUser) -> {
                    if (!byUser) return;
                    prefs.edit().putFloat("mul", v).apply();
                    removeCallbacks(resize);  // she follows the bar as you drag it, without a restart per step
                    postDelayed(resize, 90);
                });
        size.set(sizeMul());
        c2.addView(size.row, gap(a, -1, -2, 8, 0));
        c2.addView(hint(a, "Drag to make her as small or as big as you like over other apps; 100% is her usual size."));
        wander = new Switch(a);
        LinearLayout wr = switchRow("Wander", "On: she walks about and plays. Off: she stays where you put her and naps.", wander);
        wr.setPadding(0, dp(a, 14), 0, 0);
        c2.addView(wr);
        c2.addView(hint(a, "Hide her any time from the notification, or switch her off here. She never starts on her own."));
        col.addView(c2);

        on.setChecked(prefs.getBoolean("on", false));
        wander.setChecked(prefs.getBoolean("wander", true));
        on.setOnCheckedChangeListener((b, v) -> { prefs.edit().putBoolean("on", v).apply(); apply(); });
        wander.setOnCheckedChangeListener((b, v) -> { prefs.edit().putBoolean("wander", v).apply(); apply(); });
        refresh();
    }

    private LinearLayout switchRow(String title, String hint, Switch s) {
        LinearLayout row = hbox(app);
        LinearLayout t = vbox(app);
        t.addView(text(app, title, 16, TEXT, true));
        t.addView(hint(app, hint));
        row.addView(t, new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(s);
        return row;
    }

    private final Runnable resize = this::resized;

    private void resized() { if (prefs.getBoolean("on", false)) apply(); }

    /** The size you set; from the old three buttons if you haven't used the bar yet. */
    private float sizeMul() {
        if (prefs.contains("mul")) return prefs.getFloat("mul", DEFAULT_SIZE);
        int old = prefs.getInt("size", 1);
        return old == 0 ? 1.6f : old == 2 ? 3.2f : DEFAULT_SIZE;
    }

    /** Start, restyle or stop her, as the switches say. */
    void apply() {
        boolean want = prefs.getBoolean("on", false), allowed = Settings.canDrawOverlays(app);
        needPerm.setVisibility(want && !allowed ? VISIBLE : GONE);
        if (!want) { app.stopService(new Intent(app, MascotService.class)); return; }
        if (!allowed) return;
        if (Build.VERSION.SDK_INT >= 33 && app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            app.requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 2);
        app.startForegroundService(new Intent(app, MascotService.class)
                .putExtra("mul", sizeMul()).putExtra("wander", prefs.getBoolean("wander", true)));
    }

    /** Back from Settings: start her if the permission was just given. */
    void refresh() {
        boolean want = prefs.getBoolean("on", false), allowed = Settings.canDrawOverlays(app);
        if (on.isChecked() != want) on.setChecked(want);  // "Hide her" in the notification switches her off
        needPerm.setVisibility(want && !allowed ? VISIBLE : GONE);
        if (want && allowed && !MascotService.running) apply();
    }

    void tick() {
    }

}
