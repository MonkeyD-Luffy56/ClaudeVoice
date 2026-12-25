package ai.juniper.app;

import android.view.View;
import android.widget.AdapterView;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

import static ai.juniper.app.Ui.*;

/** How she sounds: her PC voice (saved on the laptop, heard there and here) and the phone's own voices. */
final class VoiceScreen extends ScrollView {
    private final MainActivity app;
    private final Pc pc;
    private final Talk talk;
    private final LinearLayout pcCard;
    private final TextView pcNote;
    private final Spinner preset, extra, pvoice;
    private final Slider amount, pitch, size, speed, prate, ppitch;
    private final List<String> presetIds = new ArrayList<>(), extraIds = new ArrayList<>();
    private List<Talk.Choice> phoneVoices = new ArrayList<>();
    private boolean painting;
    private final Runnable save = this::savePc;

    VoiceScreen(MainActivity a, Pc pc, Talk talk) {
        super(a);
        app = a;
        this.pc = pc;
        this.talk = talk;
        LinearLayout col = vbox(a);
        int p = dp(a, 14);
        col.setPadding(p, p, p, p);
        addView(col);

        LinearLayout read = card(a, "Read replies aloud");
        String[] modes = {Talk.PC, Talk.PHONE, Talk.OFF};
        int cur = java.util.Arrays.asList(modes).indexOf(talk.readWith());
        LinearLayout seg = segmented(a, new String[]{"Her PC voice", "Phone voice", "Off"}, Math.max(0, cur),
                i -> talk.prefs.edit().putString("readWith", modes[i]).apply());
        read.addView(seg, gap(a, -1, -2, 10, 0));
        read.addView(hint(a, "Her PC voice comes from your laptop. When the laptop is out of reach, the phone voice reads instead."));
        col.addView(read);

        pcCard = card(a, "Her voice on your PC");
        pcNote = hint(a, "Connect to your PC to change it.");
        pcCard.addView(pcNote);
        pcCard.addView(label(a, "Voice"));
        preset = spinner(a, new ArrayList<>());
        pcCard.addView(preset, MW);
        pcCard.addView(label(a, "Mix in"));
        extra = spinner(a, new ArrayList<>());
        pcCard.addView(extra, MW);
        Moved changed = (v, user) -> { if (user) queueSave(); };
        amount = new Slider(a, "Mix amount", 0, 1, 0.05f, v -> Math.round(v * 100) + "%", changed);
        pitch = new Slider(a, "Pitch", -6, 10, 0.5f, v -> num("%+.1f", v), changed);
        size = new Slider(a, "Small voice", 0.85f, 1.25f, 0.01f, v -> num("%.2f", v), changed);
        speed = new Slider(a, "Speed", 0.7f, 1.4f, 0.05f, v -> num("%.2fx", v), changed);
        pcCard.addView(amount.row, gap(a, -1, -2, 8, 0));
        pcCard.addView(pitch.row);
        pcCard.addView(size.row);
        pcCard.addView(speed.row);
        LinearLayout row = hbox(a);
        row.setPadding(0, dp(a, 10), 0, 0);
        Button hear = button(a, "Hear it", true), reset = button(a, "Reset sliders", false);
        hear.setOnClickListener(v -> {
            removeCallbacks(save);
            savePc();
            talk.speakPc("Hi! It's me, Juniper. This is my voice now.", null);
        });
        reset.setOnClickListener(v -> pickPreset(true));
        row.addView(hear, gap(a, -2, -2, 0, 8));
        row.addView(reset, gap(a, -2, -2, 0, 0));
        pcCard.addView(row);
        pcCard.addView(hint(a, "Saved on the PC and used from her next sentence, there and here."));
        col.addView(pcCard);
        preset.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            public void onItemSelected(AdapterView<?> p2, View v, int i, long id) { if (!painting) pickPreset(true); }
            public void onNothingSelected(AdapterView<?> p2) { }
        });
        extra.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            public void onItemSelected(AdapterView<?> p2, View v, int i, long id) {
                if (painting) return;
                if (i > 0 && amount.get() == 0) amount.set(0.3);
                queueSave();
            }
            public void onNothingSelected(AdapterView<?> p2) { }
        });

        LinearLayout phone = card(a, "Phone voice");
        phone.addView(label(a, "Voice"));
        pvoice = spinner(a, new ArrayList<>());
        phone.addView(pvoice, MW);
        Moved keep = (v, user) -> { if (user) savePhone(); };
        prate = new Slider(a, "Speed", 0.5f, 2f, 0.05f, v -> num("%.2fx", v), keep);
        ppitch = new Slider(a, "Pitch", 0.5f, 2f, 0.05f, v -> num("%.2f", v), keep);
        phone.addView(prate.row, gap(a, -1, -2, 8, 0));
        phone.addView(ppitch.row);
        LinearLayout prow = hbox(a);
        prow.setPadding(0, dp(a, 10), 0, 0);
        Button phear = button(a, "Hear it", true), preset2 = button(a, "Reset", false);
        phear.setOnClickListener(v -> {
            if (!talk.hasPhoneVoice())
                android.widget.Toast.makeText(a, "This phone has no text-to-speech voice. Install \u201cSpeech Recognition & Synthesis\u201d from Google Play.", android.widget.Toast.LENGTH_LONG).show();
            else talk.speakPhone("Hi! This is how I sound on your phone.", null);
        });
        preset2.setOnClickListener(v -> { prate.set(1); ppitch.set(1.15); savePhone(); });
        prow.addView(phear, gap(a, -2, -2, 0, 8));
        prow.addView(preset2, gap(a, -2, -2, 0, 0));
        phone.addView(prow);
        phone.addView(hint(a, "Works offline. More voices: Android Settings → Text-to-speech output."));
        col.addView(phone);
        pvoice.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            public void onItemSelected(AdapterView<?> p2, View v, int i, long id) { if (!painting) savePhone(); }
            public void onNothingSelected(AdapterView<?> p2) { }
        });
        talk.onReady = this::fillPhone;
        pc.watch(s -> enablePc(s == Pc.State.ONLINE && !presetIds.isEmpty()));
    }

    void shown() {
        fillPhone();
        if (pc.state == Pc.State.UNPAIRED) return;
        pc.json("GET", "/api/voice_settings", null, (o, err) -> { if (err == null && o != null) paint(o); });
    }

    private void enablePc(boolean on) {
        pcCard.setAlpha(on ? 1f : 0.5f);
        for (View v : new View[]{preset, extra}) v.setEnabled(on);
        boolean blend = on && !String.valueOf(preset.getSelectedItem()).startsWith("Chatterbox");
        extra.setEnabled(blend);
        for (Slider s : new Slider[]{amount, pitch, size, speed}) s.enable(blend);
    }

    @SuppressWarnings("unchecked")
    private void setItems(Spinner s, List<String> labels) {
        android.widget.ArrayAdapter<String> ad = (android.widget.ArrayAdapter<String>) s.getAdapter();
        ad.clear();
        ad.addAll(labels);
        ad.notifyDataSetChanged();
    }

    private void paint(JSONObject o) {
        painting = true;
        try {
            JSONObject c = o.getJSONObject("current");
            JSONArray ps = o.getJSONArray("presets"), xs = o.getJSONArray("extras");
            presetIds.clear();
            for (int i = 0; i < ps.length(); i++) presetIds.add(ps.getString(i));
            extraIds.clear();
            extraIds.add("");
            List<String> xl = new ArrayList<>();
            xl.add("None");
            for (int i = 0; i < xs.length(); i++) { extraIds.add(xs.getJSONObject(i).getString("id")); xl.add(xs.getJSONObject(i).getString("label")); }
            setItems(preset, presetIds);
            setItems(extra, xl);
            preset.setSelection(Math.max(0, presetIds.indexOf(c.optString("preset"))), false);
            extra.setSelection(Math.max(0, extraIds.indexOf(c.optString("extra"))), false);
            amount.set(c.optDouble("amount", 0));
            pitch.set(c.optDouble("pitch", 0));
            size.set(c.optDouble("size", 1));
            speed.set(c.optDouble("speed", 1));
            pcNote.setText(o.optBoolean("natural") ? "Pick her voice and tune it. Hear it plays her real voice from the PC."
                    : "Her offline voice isn't running on the PC (light mode or not installed), so she uses the online voice.");
        } catch (Exception e) {
            pcNote.setText("Couldn't read her voice from the PC.");
        }
        post(() -> painting = false);
        enablePc(pc.online() && !presetIds.isEmpty());
    }

    private void pickPreset(boolean fresh) {
        if (presetIds.isEmpty()) return;
        JSONObject body = new JSONObject();
        try { body.put("preset", presetIds.get(preset.getSelectedItemPosition())); } catch (Exception ignored) { }
        pc.json("POST", "/api/voice_settings", body, (o, err) -> {
            if (err == null && o != null && o.has("current")) paint(o);
            else Toast.makeText(app, "Couldn't reach the PC", Toast.LENGTH_SHORT).show();
        });
    }

    private void queueSave() { removeCallbacks(save); postDelayed(save, 450); }

    private void savePc() {
        if (presetIds.isEmpty()) return;
        JSONObject b = new JSONObject();
        try {
            b.put("preset", presetIds.get(preset.getSelectedItemPosition()));
            b.put("extra", extraIds.get(Math.max(0, extra.getSelectedItemPosition())));
            b.put("amount", amount.get());
            b.put("pitch", pitch.get());
            b.put("size", size.get());
            b.put("speed", speed.get());
        } catch (Exception ignored) { }
        pc.json("POST", "/api/voice_settings", b, (o, err) -> { });
    }

    private void fillPhone() {
        painting = true;
        phoneVoices = talk.voices();
        List<String> labels = new ArrayList<>();
        int at = 0;
        for (int i = 0; i < phoneVoices.size(); i++) {
            labels.add(phoneVoices.get(i).label);
            if (phoneVoices.get(i).name.equals(talk.phoneVoice())) at = i;
        }
        setItems(pvoice, labels);
        pvoice.setSelection(at, false);
        prate.set(talk.rate());
        ppitch.set(talk.pitch());
        post(() -> painting = false);
    }

    private void savePhone() {
        int i = pvoice.getSelectedItemPosition();
        talk.prefs.edit().putString("phoneVoice", i >= 0 && i < phoneVoices.size() ? phoneVoices.get(i).name : "")
                .putFloat("rate", prate.get()).putFloat("pitch", ppitch.get()).apply();
    }
}
