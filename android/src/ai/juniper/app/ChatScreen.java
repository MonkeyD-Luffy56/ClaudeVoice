package ai.juniper.app;

import android.Manifest;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.SystemClock;
import android.text.InputType;
import android.text.format.DateFormat;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.nio.file.Files;
import java.util.Date;

import static ai.juniper.app.Ui.*;

/** Talking with Juniper: messages, her Yes/No questions, typing and the mic. When the laptop is out of reach,
 *  the message can go to Claude instead (the Claude app, or the Claude tab). */
final class ChatScreen extends LinearLayout {
    private final MainActivity app;
    private final Pc pc;
    private final Talk talk;
    private final SharedPreferences store;
    private final LinearLayout log, banner;
    private final ScrollView scroll;
    private final EditText box;
    private final ImageButton mic, send;
    private final TextView recBar;
    private JSONArray history;
    private View dots;
    private boolean busy, recording;
    private long recStarted;
    private MediaRecorder rec;
    private File recFile;
    private String unsent = "";
    private String queued;  // typed while she was still busy

    /** Her turn is over: free the box, and send whatever was typed meanwhile. */
    private void idle() {
        thinking(false);
        busy = false;
        if (queued != null) { String q = queued; queued = null; send(q); }
    }

    ChatScreen(MainActivity a, Pc pc, Talk talk) {
        super(a);
        app = a;
        this.pc = pc;
        this.talk = talk;
        setOrientation(VERTICAL);
        store = a.getSharedPreferences("chat", 0);
        try { history = new JSONArray(store.getString("log", "[]")); } catch (Exception e) { history = new JSONArray(); }

        banner = card(a, null);
        banner.setBackground(round(0xFF3A2A22, dp(a, 12), dp(a, 1), 0xFF5A3A2C));
        banner.addView(text(a, "Your laptop isn't reachable.", 14, TEXT, true));
        banner.addView(hint(a, "You can still ask Claude, free with your own account. Juniper's memory and PC controls aren't there."));
        LinearLayout brow = hbox(a);
        brow.setPadding(0, dp(a, 8), 0, 0);  // space above as padding: a margin on a centred child pushes it off the bottom
        Button inApp = button(a, "Claude app", true), tab = button(a, "Claude tab", false);
        inApp.setOnClickListener(v -> toClaude(true));
        tab.setOnClickListener(v -> toClaude(false));
        brow.addView(inApp, gap(a, -2, -2, 0, 8));
        brow.addView(tab, gap(a, -2, -2, 0, 0));
        banner.addView(brow);
        LayoutParams blp = new LayoutParams(-1, -2);
        blp.setMargins(dp(a, 12), dp(a, 10), dp(a, 12), 0);
        addView(banner, blp);
        banner.setVisibility(GONE);

        scroll = new ScrollView(a);
        scroll.setFillViewport(true);
        log = vbox(a);
        int p = dp(a, 14);
        log.setPadding(p, p, p, p);
        scroll.addView(log);
        addView(scroll, new LayoutParams(-1, 0, 1));

        recBar = text(a, "", 13, DIM, false);
        recBar.setPadding(dp(a, 18), dp(a, 6), dp(a, 18), dp(a, 2));
        recBar.setVisibility(GONE);
        addView(recBar);

        LinearLayout compose = hbox(a);
        compose.setPadding(dp(a, 10), dp(a, 8), dp(a, 10), dp(a, 10));
        compose.setGravity(Gravity.BOTTOM);
        mic = roundButton(R.drawable.ic_mic, CARD2, TEXT);
        mic.setContentDescription("Talk");
        mic.setOnClickListener(v -> micTapped());
        compose.addView(mic, new LayoutParams(dp(a, 46), dp(a, 46)));
        box = new EditText(a);
        box.setHint("Message Juniper");
        box.setTextColor(TEXT);
        box.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        box.setMaxLines(5);
        box.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        box.setImeOptions(EditorInfo.IME_ACTION_SEND);
        box.setBackground(round(CARD, dp(a, 23), dp(a, 1), LINE));
        box.setPadding(dp(a, 16), dp(a, 11), dp(a, 16), dp(a, 11));
        box.setOnEditorActionListener((v, id, ev) -> {
            if (id == EditorInfo.IME_ACTION_SEND || ev != null && ev.getKeyCode() == KeyEvent.KEYCODE_ENTER) { sendTyped(); return true; }
            return false;
        });
        LayoutParams blp2 = new LayoutParams(0, -2, 1);
        blp2.setMargins(dp(a, 8), 0, dp(a, 8), 0);
        compose.addView(box, blp2);
        send = roundButton(R.drawable.ic_send, ACCENT, BG);
        send.setContentDescription("Send");
        send.setOnClickListener(v -> sendTyped());
        send.setOnLongClickListener(v -> { toClaude(true); return true; });
        compose.addView(send, new LayoutParams(dp(a, 46), dp(a, 46)));
        View line = new View(a);
        line.setBackgroundColor(LINE);
        addView(line, new LayoutParams(-1, dp(a, 1)));
        addView(compose);

        render();
        pc.watch(s -> banner.setVisibility(s == Pc.State.ONLINE ? GONE : VISIBLE));
    }

    private ImageButton roundButton(int icon, int bg, int fg) {
        ImageButton b = new ImageButton(app);
        b.setImageResource(icon);
        b.setColorFilter(fg);
        pressable(b, bg, dp(app, 23));
        return b;
    }

    // -- the log -----------------------------------------------------------------------------------
    private void render() {
        log.removeAllViews();
        if (history.length() == 0) {
            LinearLayout e = vbox(app);
            e.setGravity(Gravity.CENTER);
            CritterView face = new CritterView(app, Rig.PX - 1.5f, Rig.PT - .5f, Rig.PX + 19.5f, Rig.FEET + .5f, false);
            face.setOnClickListener(v -> face.tapped());
            e.addView(face, new LinearLayout.LayoutParams(dp(app, 150), dp(app, 100)));
            TextView t = text(app, "Hi! It's me, Juniper.", 17, TEXT, true);
            t.setGravity(android.view.Gravity.CENTER_HORIZONTAL);
            t.setPadding(0, dp(app, 12), 0, dp(app, 4));
            e.addView(t);
            TextView h = hint(app, "Ask me anything, or tap the mic and talk.\nI answer from your PC, with everything I remember.");
            h.setGravity(Gravity.CENTER);
            e.addView(h);
            log.addView(e, new LayoutParams(-1, -1));
            log.setGravity(Gravity.CENTER);
            return;
        }
        log.setGravity(Gravity.TOP);
        for (int i = 0; i < history.length(); i++) {
            JSONObject m = history.optJSONObject(i);
            if (m != null) log.addView(bubble(m.optString("who"), m.optString("text"), m.optLong("at")));
        }
        bottom();
    }

    private void bottom() { scroll.post(() -> scroll.fullScroll(View.FOCUS_DOWN)); }

    private View bubble(String who, String text, long at) {
        boolean me = who.equals("me"), note = who.equals("note"), claude = who.equals("claude");
        LinearLayout b = vbox(app);
        b.setPadding(dp(app, 13), dp(app, 9), dp(app, 13), dp(app, 8));
        TextView t = text(app, text, note ? 13 : 15.5f, me ? BG : note || claude ? DIM : TEXT, false);
        t.setTextIsSelectable(false);
        b.addView(t);
        if (!note) {
            TextView time = text(app, DateFormat.getTimeFormat(app).format(new Date(at)), 11, me ? 0x991B1714 : 0x80F3ECE4, false);
            b.addView(time);
        }
        float r = dp(app, 18), s = dp(app, 6);
        android.graphics.drawable.GradientDrawable g = round(me ? ACCENT : note ? 0 : claude ? CARD : CARD2, r);
        g.setCornerRadii(me ? new float[]{r, r, r, r, s, s, r, r} : new float[]{r, r, r, r, r, r, s, s});
        if (claude) g.setStroke(dp(app, 1), LINE);
        b.setBackground(g);
        LayoutParams lp = new LayoutParams(-2, -2);
        lp.topMargin = dp(app, 8);
        lp.gravity = me || claude ? Gravity.END : note ? Gravity.CENTER_HORIZONTAL : Gravity.START;
        b.setLayoutParams(lp);
        t.setMaxWidth((int) (getResources().getDisplayMetrics().widthPixels * 0.78));
        if (note) t.setGravity(Gravity.CENTER);
        if (!note) b.setOnLongClickListener(v -> { menu(v, text, who.equals("her")); return true; });
        return b;
    }

    private void menu(View v, String text, boolean hers) {
        PopupMenu m = new PopupMenu(app, v);
        m.getMenu().add(0, 1, 0, "Copy");
        m.getMenu().add(0, 2, 0, "Ask Claude about this");
        if (hers) m.getMenu().add(0, 3, 0, "Read aloud");
        m.setOnMenuItemClickListener(i -> {
            if (i.getItemId() == 1) {
                app.getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Juniper", text));
                Toast.makeText(app, "Copied", Toast.LENGTH_SHORT).show();
            } else if (i.getItemId() == 2) app.handOff(text);
            else talk.reply(text, null);
            return true;
        });
        m.show();
    }

    void add(String who, String text) {
        if (history.length() == 0) { history.put(item(who, text)); render(); }
        else { JSONObject m = item(who, text); history.put(m); log.addView(bubble(who, text, m.optLong("at"))); }
        while (history.length() > 300) history.remove(0);
        store.edit().putString("log", history.toString()).apply();
        if (dots != null) { log.removeView(dots); log.addView(dots); }
        bottom();
    }

    private static JSONObject item(String who, String text) {
        JSONObject o = new JSONObject();
        try { o.put("who", who); o.put("text", text); o.put("at", System.currentTimeMillis()); } catch (Exception ignored) { }
        return o;
    }

    void clear() { history = new JSONArray(); store.edit().putString("log", "[]").apply(); render(); }

    private void thinking(boolean on) {
        if (on && dots == null) {
            dots = text(app, "• • •", 18, DIM, true);
            dots.setPadding(dp(app, 16), dp(app, 6), dp(app, 16), dp(app, 8));
            dots.setBackground(round(CARD2, dp(app, 18)));
            LayoutParams lp = new LayoutParams(-2, -2);
            lp.topMargin = dp(app, 8);
            dots.setLayoutParams(lp);
            dots.animate().alpha(0.35f).setDuration(600).withEndAction(this::pulse).start();
            log.addView(dots);
            bottom();
        } else if (!on && dots != null) { log.removeView(dots); dots = null; }
        app.mood(on ? "think" : "");
    }

    private void pulse() {
        if (dots == null) return;
        View d = dots;
        d.animate().alpha(d.getAlpha() < 0.5f ? 1f : 0.35f).setDuration(600).withEndAction(this::pulse).start();
    }

    // -- sending -----------------------------------------------------------------------------------
    private void sendTyped() {
        String t = box.getText().toString().trim();
        if (t.isEmpty()) return;
        if (busy) {  // she's still answering or reading aloud: show it now, send it the moment she's free
            if (queued != null) return;
            queued = t;
            box.setText("");
            add("me", t);
            talk.hush();
            return;
        }
        box.setText("");
        talk.hush();
        add("me", t);
        send(t);
    }

    private void send(String t) {
        busy = true;
        thinking(true);
        JSONObject body = new JSONObject();
        try { body.put("text", t); } catch (Exception ignored) { }
        pc.json("POST", "/api/ask", body, (o, err) -> started(o, err, t));
    }

    private void started(JSONObject o, String err, String text) {
        if (err != null) {
            if (queued != null) { unsent = queued; queued = null; }
            else unsent = text == null ? "" : text;
            thinking(false);
            busy = false;
            add("note", "pin".equals(err) ? "This PC's certificate changed. Pair again on the PC screen to be safe."
                    : "unpaired".equals(err) ? "The PC logged this phone out. Pair again on the PC screen."
                    : "offline".equals(err) ? "Your laptop isn't reachable. You can ask Claude instead (buttons above)." : err);
            return;
        }
        if (text == null && !o.optString("heard").isEmpty()) add("me", o.optString("heard"));
        if (!o.optString("error").isEmpty()) { add("note", o.optString("error")); idle(); return; }
        String job = o.optString("job");
        if (job.isEmpty()) { idle(); return; }
        follow(job, 0, 0, null);
    }

    private void follow(String job, int shown, int tries, String asked) {
        pc.post(() -> pc.json("GET", "/api/job/" + job, null, (o, err) -> {
            if (err != null || o == null) {
                if (tries > 25) { add("note", "Lost touch with the PC; the answer may show up there."); idle(); }
                else follow(job, shown, tries + 1, asked);
                return;
            }
            JSONArray msgs = o.optJSONArray("messages");
            int n = shown;
            boolean done = o.optBoolean("done");
            if (msgs != null && n < msgs.length()) {
                String text = msgs.optString(n);
                thinking(false);
                add("her", text);
                int next = n + 1;
                talk.reply(text, () -> { if (!done || next < msgs.length()) thinking(true); follow(job, next, 0, asked); });
                return;
            }
            String q = o.isNull("question") ? null : o.optString("question", null);
            String nowAsked = asked;
            if (q != null && !q.equals(asked)) { nowAsked = q; ask(job, q); }
            if (done) { idle(); return; }
            follow(job, n, 0, nowAsked);
        }), tries < 8 ? 500 : 900);
    }

    private void ask(String job, String q) {
        thinking(false);
        LinearLayout c = card(app, null);
        c.setBackground(round(CARD, dp(app, 14), dp(app, 1), ACCENT2));
        c.addView(text(app, q, 15.5f, TEXT, false));
        LinearLayout row = hbox(app);
        row.setPadding(0, dp(app, 10), 0, 0);
        Button yes = button(app, "Yes", true), no = button(app, "No", false);
        row.addView(yes, gap(app, -2, -2, 0, 8));
        row.addView(no, gap(app, -2, -2, 0, 0));
        c.addView(row);
        View.OnClickListener answer = v -> {
            boolean y = v == yes;
            row.removeAllViews();
            row.addView(hint(app, y ? "You said yes." : "You said no."));
            JSONObject body = new JSONObject();
            try { body.put("yes", y); } catch (Exception ignored) { }
            pc.json("POST", "/api/job/" + job + "/answer", body, (o, e) -> { });
            thinking(true);
        };
        yes.setOnClickListener(answer);
        no.setOnClickListener(answer);
        LayoutParams lp = new LayoutParams(-2, -2);
        lp.topMargin = dp(app, 8);
        log.addView(c, lp);
        bottom();
        talk.reply(q, null);
    }

    private void toClaude(boolean realApp) {
        String t = box.getText().toString().trim();
        if (t.isEmpty()) t = unsent;
        if (realApp) app.handOff(t); else app.showClaude(t);
        if (!t.isEmpty()) { add("claude", "Sent to Claude: " + t); box.setText(""); unsent = ""; }
    }

    /** Text shared from another app (say, a Claude answer): put in the box for you to send or edit. */
    void prefill(String text) {
        box.setText(text);
        box.setSelection(box.getText().length());
        box.requestFocus();
    }

    // -- the mic -----------------------------------------------------------------------------------
    private final Runnable tickRec = new Runnable() {
        @Override public void run() {
            if (!recording) return;
            long s = (SystemClock.elapsedRealtime() - recStarted) / 1000;
            recBar.setText(String.format(java.util.Locale.US, "●  %d:%02d  Listening… tap the mic to send, long-press it to cancel", s / 60, s % 60));
            if (s >= 60) micTapped();
            else recBar.postDelayed(this, 250);
        }
    };

    private void micTapped() {
        if (!recording) {
            if (busy) {  // stop her reading; the mic is free once her answer is finished
                talk.hush();
                Toast.makeText(app, "Still answering. Tap the mic again in a moment.", Toast.LENGTH_SHORT).show();
                return;
            }
            if (app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                app.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
                return;
            }
            talk.hush();
            if (!startRec()) { Toast.makeText(app, "Couldn't start the microphone", Toast.LENGTH_SHORT).show(); return; }
            recording = true;
            recStarted = SystemClock.elapsedRealtime();
            mic.setBackground(round(BAD, dp(app, 23)));
            mic.setOnLongClickListener(v -> { cancelRec(); return true; });
            recBar.setVisibility(VISIBLE);
            tickRec.run();
            app.mood("listen");
            return;
        }
        long held = SystemClock.elapsedRealtime() - recStarted;
        stopRecUi();
        stopRec();
        if (held < 700) { recFile.delete(); return; }
        busy = true;
        thinking(true);
        try {
            byte[] audio = Files.readAllBytes(recFile.toPath());
            recFile.delete();
            pc.upload("/api/voice", audio, "audio/mp4", (o, err) -> started(o, err, null));
        } catch (Exception e) {
            idle();
        }
    }

    private void cancelRec() { stopRecUi(); stopRec(); if (recFile != null) recFile.delete(); app.mood(""); }

    private void stopRecUi() {
        recording = false;
        recBar.setVisibility(GONE);
        pressable(mic, CARD2, dp(app, 23));
        mic.setOnLongClickListener(null);
    }

    private boolean startRec() {
        try {
            recFile = new File(app.getCacheDir(), "said.m4a");
            rec = Build.VERSION.SDK_INT >= 31 ? new MediaRecorder(app) : new MediaRecorder();
            rec.setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION);
            rec.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
            rec.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
            rec.setAudioSamplingRate(16000);
            rec.setAudioEncodingBitRate(48000);
            rec.setOutputFile(recFile.getAbsolutePath());
            rec.prepare();
            rec.start();
            return true;
        } catch (Exception e) {
            stopRec();
            return false;
        }
    }

    private void stopRec() {
        if (rec != null) {
            try { rec.stop(); } catch (RuntimeException ignored) { }
            rec.release();
            rec = null;
        }
    }

    void micAllowed(boolean ok) {
        add("note", ok ? "Microphone allowed. Tap the mic to talk." : "Without the microphone you can still type.");
    }

    void close() { cancelRec(); }

}
