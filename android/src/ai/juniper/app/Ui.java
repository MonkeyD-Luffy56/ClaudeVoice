package ai.juniper.app;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.Spinner;
import android.widget.TextView;

import java.io.InputStream;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;

/** Juniper's look, for screens built in code: warm dark cards, orange accents, crisp pixel sprites. */
final class Ui {
    static final int BG = Color.parseColor("#1B1714"), CARD = Color.parseColor("#26211D"), CARD2 = Color.parseColor("#2F2924"),
            LINE = Color.parseColor("#3A332D"), TEXT = Color.parseColor("#F3ECE4"), DIM = Color.parseColor("#A89D92"),
            ACCENT = Color.parseColor("#D97757"), ACCENT2 = Color.parseColor("#B4583A"), OK = Color.parseColor("#6FBF73"),
            BAD = Color.parseColor("#E0675A"), WARN = Color.parseColor("#E0B25A"), NAV = Color.parseColor("#1F1A17");
    static final LinearLayout.LayoutParams MW = new LinearLayout.LayoutParams(-1, -2);

    private Ui() { }

    static int dp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics()));
    }

    static GradientDrawable round(int color, float radiusPx) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(radiusPx);
        return g;
    }

    static GradientDrawable round(int color, float radiusPx, int stroke, int strokeColor) {
        GradientDrawable g = round(color, radiusPx);
        g.setStroke(stroke, strokeColor);
        return g;
    }

    static View pressable(View v, int color, float r) {
        v.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), round(color, r), round(Color.WHITE, r)));
        v.setClickable(true);
        return v;
    }

    static TextView text(Context c, CharSequence s, float sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setLineSpacing(0, 1.12f);
        return t;
    }

    static TextView hint(Context c, CharSequence s) {
        TextView t = text(c, s, 13, DIM, false);
        t.setPadding(0, dp(c, 4), 0, 0);
        return t;
    }

    static LinearLayout vbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout hbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        l.setBaselineAligned(false);  // baseline alignment pushes Buttons down and cuts off their bottom
        return l;
    }

    /** A rounded card with a title; add rows to it. */
    static LinearLayout card(Context c, String title) {
        LinearLayout l = vbox(c);
        int p = dp(c, 15);
        l.setPadding(p, p, p, p);
        l.setBackground(round(CARD, dp(c, 16), dp(c, 1), LINE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(c, 12);
        l.setLayoutParams(lp);
        if (title != null) l.addView(text(c, title, 16, TEXT, true));
        return l;
    }

    static Button button(Context c, String label, boolean primary) {
        Button b = new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(primary ? BG : TEXT);
        b.setStateListAnimator(null);
        b.setMinHeight(dp(c, 44));
        b.setMinimumHeight(dp(c, 44));
        b.setPadding(dp(c, 18), 0, dp(c, 18), 0);
        pressable(b, primary ? ACCENT : CARD2, dp(c, 12));
        return b;
    }

    static LinearLayout.LayoutParams gap(Context c, int w, int h, int top, int right) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(w, h);
        lp.topMargin = dp(c, top);
        lp.rightMargin = dp(c, right);
        return lp;
    }

    interface Pick { void on(int index); }

    /** Segmented buttons (one chosen). Returns the row; call select via the tag "select". */
    static LinearLayout segmented(Context c, String[] labels, int chosen, Pick pick) {
        LinearLayout row = hbox(c);
        int p = dp(c, 3);
        row.setPadding(p, p, p, p);
        row.setBackground(round(CARD2, dp(c, 12)));
        TextView[] items = new TextView[labels.length];
        Runnable[] paint = new Runnable[1];
        int[] cur = {chosen};
        paint[0] = () -> {
            for (int i = 0; i < items.length; i++) {
                boolean on = i == cur[0];
                items[i].setTextColor(on ? BG : DIM);
                items[i].setTypeface(on ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
                items[i].setBackground(on ? round(ACCENT, dp(c, 9)) : null);
            }
        };
        for (int i = 0; i < labels.length; i++) {
            TextView t = text(c, labels[i], 14, DIM, false);
            t.setGravity(Gravity.CENTER);
            t.setPadding(0, dp(c, 10), 0, dp(c, 10));
            final int k = i;
            t.setOnClickListener(v -> { cur[0] = k; paint[0].run(); pick.on(k); });
            items[i] = t;
            row.addView(t, new LinearLayout.LayoutParams(0, -2, 1));
        }
        paint[0].run();
        row.setTag((Pick) i -> { cur[0] = i; paint[0].run(); });
        return row;
    }

    interface Format { String of(float v); }
    interface Moved { void on(float v, boolean byUser); }

    /** A labelled slider over [lo, hi] in steps; set()/get() through the returned holder. */
    static final class Slider {
        final LinearLayout row;
        final SeekBar bar;
        final TextView value;
        final float lo, step;
        final Format fmt;

        Slider(Context c, String label, float lo, float hi, float step, Format fmt, Moved moved) {
            this.lo = lo; this.step = step; this.fmt = fmt;
            row = hbox(c);
            row.setPadding(0, dp(c, 4), 0, dp(c, 4));
            TextView l = text(c, label, 13.5f, DIM, false);
            row.addView(l, new LinearLayout.LayoutParams(dp(c, 92), -2));
            bar = new SeekBar(c);
            bar.setMax(Math.round((hi - lo) / step));
            row.addView(bar, new LinearLayout.LayoutParams(0, -2, 1));
            value = text(c, "", 13.5f, TEXT, false);
            value.setGravity(Gravity.END);
            row.addView(value, new LinearLayout.LayoutParams(dp(c, 52), -2));
            bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
                public void onProgressChanged(SeekBar s, int p, boolean user) { value.setText(fmt.of(get())); if (moved != null) moved.on(get(), user); }
                public void onStartTrackingTouch(SeekBar s) { }
                public void onStopTrackingTouch(SeekBar s) { }
            });
        }

        float get() { return lo + bar.getProgress() * step; }

        void set(double v) { bar.setProgress(Math.round((float) ((v - lo) / step))); value.setText(fmt.of(get())); }

        void enable(boolean on) { bar.setEnabled(on); row.setAlpha(on ? 1f : 0.45f); }
    }

    static String num(String pattern, float v) { return String.format(Locale.US, pattern, v); }

    static Spinner spinner(Context c, List<String> items) {
        Spinner s = new Spinner(c, Spinner.MODE_DROPDOWN);
        ArrayAdapter<String> a = new ArrayAdapter<String>(c, android.R.layout.simple_spinner_item, items) {
            @Override public View getView(int p, View v, ViewGroup g) { return style(super.getView(p, v, g), false); }
            @Override public View getDropDownView(int p, View v, ViewGroup g) { return style(super.getDropDownView(p, v, g), true); }
            private View style(View v, boolean drop) {
                TextView t = (TextView) v;
                t.setTextColor(TEXT);
                t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
                t.setEllipsize(TextUtils.TruncateAt.END);
                t.setSingleLine(true);
                t.setPadding(dp(c, 12), dp(c, drop ? 12 : 10), dp(c, 12), dp(c, drop ? 12 : 10));
                return v;
            }
        };
        s.setAdapter(a);
        s.setBackground(round(CARD2, dp(c, 10), dp(c, 1), LINE));
        s.setPopupBackgroundDrawable(round(CARD2, dp(c, 10)));
        return s;
    }

    static TextView label(Context c, String s) {
        TextView t = text(c, s, 12.5f, DIM, false);
        t.setPadding(0, dp(c, 12), 0, dp(c, 4));
        return t;
    }

    // -- sprites -----------------------------------------------------------------------------------
    private static final HashMap<String, Bitmap> SPRITES = new HashMap<>();

    /** One of Juniper's poses, scaled up with hard pixel edges. */
    static Bitmap sprite(Context c, String pose, int scale) {
        String key = pose + "@" + scale;
        Bitmap b = SPRITES.get(key);
        if (b != null) return b;
        try (InputStream in = c.getAssets().open("sprites/" + pose + ".png")) {
            Bitmap raw = BitmapFactory.decodeStream(in);
            b = Bitmap.createScaledBitmap(raw, raw.getWidth() * scale, raw.getHeight() * scale, false);
            SPRITES.put(key, b);
            return b;
        } catch (Exception e) {
            return pose.equals("idle") ? null : sprite(c, "idle", scale);
        }
    }
}
