package ai.juniper.app;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebChromeClient;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.TextView;
import android.widget.Toast;

import static ai.juniper.app.Ui.*;

/** JuniperAI on the phone, all native screens: Chat (through your PC), Claude (your account, inside the app),
 *  Voice, Juniper (on your screen) and PC (pairing). */
public class MainActivity extends Activity {
    static final int PICK_FILE = 10, MIC_FOR_CLAUDE = 3;
    static final String CLAUDE_APP = "com.anthropic.claude";
    private Pc pc;
    private Talk talk;
    private ChatScreen chat;
    private ClaudeScreen claude;
    private VoiceScreen voice;
    private BuddyScreen buddy;
    private LinkScreen link;
    private View[] screens;
    private final LinearLayout[] tabs = new LinearLayout[5];
    private int current = -1;
    private CritterView face;
    private TextView status;
    private View dot;
    private String mood = "";
    private int beat;
    private final Handler h = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        pc = new Pc(this);
        talk = new Talk(this, pc);

        LinearLayout root = vbox(this);
        root.setBackgroundColor(BG);
        root.setOnApplyWindowInsetsListener((v, in) -> {  // keep clear of the status bar, nav bar and keyboard
            int top = in.getSystemWindowInsetTop(), bottom = in.getSystemWindowInsetBottom();
            v.setPadding(0, top, 0, bottom);
            return in.consumeSystemWindowInsets();
        });
        root.addView(header());
        View line = new View(this);
        line.setBackgroundColor(LINE);
        root.addView(line, new LinearLayout.LayoutParams(-1, dp(this, 1)));

        FrameLayout body = new FrameLayout(this);
        chat = new ChatScreen(this, pc, talk);
        claude = new ClaudeScreen(this);
        voice = new VoiceScreen(this, pc, talk);
        buddy = new BuddyScreen(this);
        link = new LinkScreen(this, pc);
        screens = new View[]{chat, claude, voice, buddy, link};
        for (View s : screens) { s.setVisibility(View.GONE); body.addView(s, new FrameLayout.LayoutParams(-1, -1)); }
        root.addView(body, new LinearLayout.LayoutParams(-1, 0, 1));
        root.addView(nav());
        setContentView(root);

        pc.watch(this::paintStatus);
        show(pc.net.paired() ? 0 : 4);
        handleShare(getIntent());
        h.post(animate);
    }

    // -- header --------------------------------------------------------------------------------------
    private View header() {
        LinearLayout top = hbox(this);
        top.setPadding(dp(this, 14), dp(this, 10), dp(this, 6), dp(this, 10));
        face = new CritterView(this, Rig.PX - 1.5f, Rig.PT + .5f, Rig.PX + 19.5f, Rig.FEET + .5f, false);
        face.setOnClickListener(v -> face.tapped());
        top.addView(face, new LinearLayout.LayoutParams(dp(this, 57), dp(this, 35)));
        LinearLayout who = vbox(this);
        who.setPadding(dp(this, 12), 0, 0, 0);
        who.addView(text(this, "Juniper", 17.5f, TEXT, true));
        LinearLayout st = hbox(this);
        dot = new View(this);
        st.addView(dot, new LinearLayout.LayoutParams(dp(this, 8), dp(this, 8)));
        status = text(this, "", 12.5f, DIM, false);
        status.setPadding(dp(this, 6), 0, 0, 0);
        st.addView(status);
        st.setOnClickListener(v -> { if (!pc.online()) show(4); });
        who.addView(st);
        top.addView(who, new LinearLayout.LayoutParams(0, -2, 1));
        ImageButton more = new ImageButton(this);
        more.setImageResource(R.drawable.ic_more);
        more.setColorFilter(DIM);
        more.setContentDescription("More");
        pressable(more, 0, dp(this, 20));
        more.setOnClickListener(v -> {
            PopupMenu m = new PopupMenu(this, v);
            m.getMenu().add(0, 1, 0, "New conversation");
            m.getMenu().add(0, 2, 0, "Clear chat on this phone");
            m.setOnMenuItemClickListener(i -> {
                if (i.getItemId() == 2) chat.clear();
                else pc.json("POST", "/api/reset", new org.json.JSONObject(), (o, e) -> chat.add("note",
                        e == null ? "New conversation: she starts fresh (her memory stays)." : "Couldn't reach the PC to start a new conversation."));
                return true;
            });
            m.show();
        });
        top.addView(more, new LinearLayout.LayoutParams(dp(this, 44), dp(this, 44)));
        return top;
    }

    private void paintStatus(Pc.State s) {
        int color;
        String t;
        switch (s) {
            case ONLINE: color = OK; t = "On your PC"; break;
            case OFFLINE: color = BAD; t = "Laptop not reachable"; break;
            case CERT_CHANGED: color = WARN; t = "PC's certificate changed: pair again"; break;
            case LOGGED_OUT: color = WARN; t = "Logged out on the PC: pair again"; break;
            default: color = WARN; t = "Not connected: tap to set up";
        }
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.OVAL);
        g.setColor(color);
        dot.setBackground(g);
        status.setText(t);
    }

    void mood(String m) {
        mood = m == null ? "" : m;
        MascotService.mood(mood);
    }

    private final Runnable animate = new Runnable() {  // the Juniper tab's own bits; she animates herself
        @Override public void run() {
            if (current == 3) buddy.tick();
            h.postDelayed(this, 500);
        }
    };

    // -- tabs --------------------------------------------------------------------------------------------
    private View nav() {
        LinearLayout bar = hbox(this);
        bar.setBackgroundColor(NAV);
        int[] icons = {R.drawable.ic_chat, R.drawable.ic_claude, R.drawable.ic_voice, R.drawable.ic_buddy, R.drawable.ic_pc};
        String[] names = {"Chat", "Claude", "Voice", "Juniper", "PC"};
        for (int i = 0; i < 5; i++) {
            LinearLayout t = vbox(this);
            t.setGravity(Gravity.CENTER);
            t.setPadding(0, dp(this, 8), 0, dp(this, 8));
            ImageView ic = new ImageView(this);
            ic.setImageResource(icons[i]);
            t.addView(ic, new LinearLayout.LayoutParams(dp(this, 22), dp(this, 22)));
            TextView label = text(this, names[i], 11.5f, DIM, false);
            label.setGravity(Gravity.CENTER_HORIZONTAL);
            t.addView(label);
            final int k = i;
            t.setOnClickListener(v -> show(k));
            t.setContentDescription(names[i]);
            tabs[i] = t;
            bar.addView(t, new LinearLayout.LayoutParams(0, -2, 1));
        }
        return bar;
    }

    void show(int i) {
        if (i == current) return;
        current = i;
        for (int k = 0; k < screens.length; k++) {
            screens[k].setVisibility(k == i ? View.VISIBLE : View.GONE);
            int c = k == i ? ACCENT : DIM;
            ((ImageView) tabs[k].getChildAt(0)).setColorFilter(c);
            ((TextView) tabs[k].getChildAt(1)).setTextColor(c);
        }
        if (i == 1) claude.shown();
        if (i == 2) voice.shown();
        if (i == 3) buddy.refresh();
        if (i == 4) link.refresh();
    }

    // -- Claude: inside the app, and the real app ------------------------------------------------------
    boolean hasClaudeApp() {
        try { getPackageManager().getPackageInfo(CLAUDE_APP, 0); return true; }
        catch (PackageManager.NameNotFoundException e) { return false; }
    }

    /** Hand text to the official Claude app; without it, the Claude tab here. */
    void handOff(String text) {
        if (hasClaudeApp()) {
            try {
                if (text != null && !text.isEmpty())
                    startActivity(new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text).setPackage(CLAUDE_APP));
                else startActivity(getPackageManager().getLaunchIntentForPackage(CLAUDE_APP));
                return;
            } catch (ActivityNotFoundException | NullPointerException ignored) { }
        }
        Toast.makeText(this, "The Claude app isn't installed, so it's opening in the Claude tab.", Toast.LENGTH_SHORT).show();
        showClaude(text);
    }

    void showClaude(String text) { claude.ask(text); show(1); }

    void toJuniper(String text) { show(0); chat.prefill(text); }

    void paired() { show(0); chat.add("note", "Connected to your PC."); }

    private void handleShare(Intent i) {
        if (i != null && Intent.ACTION_SEND.equals(i.getAction()) && "text/plain".equals(i.getType())) {
            String t = i.getStringExtra(Intent.EXTRA_TEXT);
            if (t != null && !t.trim().isEmpty()) toJuniper(t.trim());
        }
    }

    @Override protected void onNewIntent(Intent i) { super.onNewIntent(i); setIntent(i); handleShare(i); }

    // -- lifecycle -------------------------------------------------------------------------------------
    private final Runnable ping = new Runnable() {
        @Override public void run() { pc.ping(); h.postDelayed(this, 30000); }
    };

    @Override protected void onResume() { super.onResume(); claude.resume(); buddy.refresh(); h.post(ping); }

    @Override protected void onPause() { super.onPause(); claude.pause(); h.removeCallbacks(ping); }

    @Override
    protected void onDestroy() {
        h.removeCallbacksAndMessages(null);
        talk.close();
        chat.close();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (current == 1 && claude.back()) return;
        if (current != 0) { show(0); return; }
        moveTaskToBack(true);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == PICK_FILE) claude.picked(WebChromeClient.FileChooserParams.parseResult(res, data));
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        boolean ok = res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED;
        if (code == 1) chat.micAllowed(ok);
        if (code == MIC_FOR_CLAUDE) claude.micAnswer(ok);
    }

}
