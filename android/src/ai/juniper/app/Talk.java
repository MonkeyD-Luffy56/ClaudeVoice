package ai.juniper.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;

import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/** Her voice on the phone: the PC's voice (played from the laptop's audio) or the phone's own Android voices. */
final class Talk {
    static final String PC = "pc", PHONE = "phone", OFF = "off";
    private final Context ctx;
    private final Pc pc;
    final SharedPreferences prefs;
    private final TextToSpeech tts;
    private volatile boolean ready;
    private MediaPlayer player;
    private Runnable after;
    private final Handler main = new Handler(Looper.getMainLooper());
    Runnable onReady;

    Talk(Context c, Pc pc) {
        ctx = c;
        this.pc = pc;
        prefs = c.getSharedPreferences("voice", Context.MODE_PRIVATE);
        tts = new TextToSpeech(c, s -> {
            ready = s == TextToSpeech.SUCCESS;
            if (onReady != null) main.post(onReady);
        });
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            public void onStart(String u) { }
            public void onDone(String u) { main.post(Talk.this::finished); }
            @Override public void onError(String u) { main.post(Talk.this::finished); }
        });
    }

    boolean hasPhoneVoice() { return ready; }

    String readWith() { return prefs.getString("readWith", PC); }
    String phoneVoice() { return prefs.getString("phoneVoice", ""); }
    float rate() { return prefs.getFloat("rate", 1f); }
    float pitch() { return prefs.getFloat("pitch", 1.15f); }

    static final class Choice {
        final String name, label;
        Choice(String n, String l) { name = n; label = l; }
    }

    /** Installed phone voices, English first. */
    List<Choice> voices() {
        ArrayList<Choice> out = new ArrayList<>();
        out.add(new Choice("", "Phone default"));
        if (!ready || tts.getVoices() == null) return out;
        ArrayList<Voice> list = new ArrayList<>(tts.getVoices());
        Collections.sort(list, (x, y) -> {
            int ex = x.getLocale().getLanguage().equals("en") ? 0 : 1, ey = y.getLocale().getLanguage().equals("en") ? 0 : 1;
            return ex != ey ? ex - ey : x.getName().compareTo(y.getName());
        });
        for (Voice v : list) {
            if (v.getFeatures() != null && v.getFeatures().contains("notInstalled")) continue;
            String nice = v.getName().replaceAll("(?i)^[a-z]{2,3}-[a-z]{2,3}-x-", "").replaceAll("-(local|network)$", "");
            out.add(new Choice(v.getName(), v.getLocale().getDisplayName(Locale.ENGLISH) + " · " + nice
                    + (v.isNetworkConnectionRequired() ? " (online)" : "")));
        }
        return out;
    }

    /** Stop talking; whatever was waiting for the end of the sentence goes on. */
    void hush() {
        Runnable r = after;
        stopNow();
        if (r != null) main.post(r);
    }

    private void stopNow() {
        after = null;
        tts.stop();
        if (player != null) { player.release(); player = null; }
        MascotService.mood("");
    }

    private void finished() {
        MascotService.mood("");
        Runnable r = after;
        after = null;
        if (r != null) r.run();
    }

    void speakPhone(String text, Runnable done) {
        stopNow();
        after = done;
        if (!ready) { finished(); return; }
        String want = phoneVoice();
        if (!want.isEmpty() && tts.getVoices() != null)
            for (Voice v : tts.getVoices()) if (v.getName().equals(want)) { tts.setVoice(v); break; }
        tts.setSpeechRate(rate());
        tts.setPitch(pitch());
        MascotService.mood("talk");
        if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "j" + System.nanoTime()) != TextToSpeech.SUCCESS) finished();
    }

    /** Her own voice from the PC; on any failure the phone voice reads it instead. */
    void speakPc(String text, Runnable done) {
        stopNow();
        pc.bytes("/api/tts?pc=1&text=" + Uri.encode(text.length() > 1500 ? text.substring(0, 1500) : text), (r, err) -> {
            if (err != null || r == null || r.body.length < 100) { speakPhone(text, done); return; }
            try {
                File f = new File(ctx.getCacheDir(), r.type.contains("wav") ? "say.wav" : "say.mp3");
                try (FileOutputStream o = new FileOutputStream(f)) { o.write(r.body); }
                stopNow();
                after = done;
                player = new MediaPlayer();
                player.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
                player.setDataSource(f.getAbsolutePath());
                player.setOnCompletionListener(m -> { m.release(); if (player == m) player = null; finished(); });
                player.setOnErrorListener((m, a, b) -> { m.release(); if (player == m) player = null; finished(); return true; });
                player.prepare();
                MascotService.mood("talk");
                player.start();
            } catch (Exception e) {
                speakPhone(text, done);
            }
        });
    }

    /** A reply read the way you chose on the Voice screen. */
    void reply(String text, Runnable done) {
        String how = readWith();
        if (OFF.equals(how) || text == null || text.isEmpty()) { if (done != null) done.run(); return; }
        if (PC.equals(how) && pc.online()) speakPc(text, done);
        else speakPhone(text, done);
    }

    void close() { stopNow(); tts.shutdown(); }
}
