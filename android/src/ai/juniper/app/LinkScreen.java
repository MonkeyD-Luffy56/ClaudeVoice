package ai.juniper.app;

import android.text.InputType;
import android.util.TypedValue;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import static ai.juniper.app.Ui.*;

/** Pairing with JuniperAI on your PC: its address and the 6-digit code from "Connect phone…". */
final class LinkScreen extends ScrollView {
    private final MainActivity app;
    private final Pc pc;
    private final EditText host, code;
    private final TextView msg;
    private final LinearLayout paired;
    private final Button connect;

    LinkScreen(MainActivity a, Pc pc) {
        super(a);
        app = a;
        this.pc = pc;
        LinearLayout col = vbox(a);
        int p = dp(a, 14);
        col.setPadding(p, p, p, p);
        addView(col);

        LinearLayout c = card(a, "Connect to your PC");
        c.addView(hint(a, "1. On the laptop, right-click Juniper and choose \u201cConnect phone…\u201d.\n"
                + "2. Type the address and the 6-digit code it shows. The phone must be on the same Wi-Fi."));
        c.addView(label(a, "PC address"));
        host = field("192.168.1.20:8765", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        host.setText(pc.net.host());
        c.addView(host, MW);
        c.addView(label(a, "Code"));
        code = field("123456", InputType.TYPE_CLASS_NUMBER);
        c.addView(code, MW);
        connect = button(a, "Connect", true);
        connect.setOnClickListener(v -> pair());
        c.addView(connect, gap(a, -1, -2, 14, 0));
        msg = hint(a, "");
        c.addView(msg);
        col.addView(c);

        paired = card(a, "Connected");
        paired.addView(hint(a, "This phone trusts only the PC it paired with. If the PC's address changes, pair again."));
        Button forget = button(a, "Forget this PC", false);
        forget.setOnClickListener(v -> { pc.forget(); host.setText(""); refresh(); });
        paired.addView(forget, gap(a, -1, -2, 10, 0));
        col.addView(paired);

        LinearLayout what = card(a, "What works from the phone");
        what.addView(hint(a, "Everything you'd ask her on the laptop: chat, questions, reminders and PC tasks, with the same memory. "
                + "Watching videos on her own stays on the PC. Anything risky still asks for your yes here.\n\n"
                + "No PC nearby? The Claude tab and the Claude app work on their own, free with your account."));
        col.addView(what);
        pc.watch(s -> refresh());
    }

    private EditText field(String hint, int type) {
        EditText e = new EditText(app);
        e.setHint(hint);
        e.setInputType(type);
        e.setSingleLine(true);
        e.setTextColor(TEXT);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        e.setBackground(round(CARD2, dp(app, 10), dp(app, 1), LINE));
        e.setPadding(dp(app, 12), dp(app, 11), dp(app, 12), dp(app, 11));
        return e;
    }

    void refresh() { paired.setVisibility(pc.net.paired() ? VISIBLE : GONE); }

    /** "https://192.168.1.5:8765/" or "192.168.1.5" -> "192.168.1.5:8765". */
    static String cleanHost(String h) {
        h = h.trim().replaceFirst("(?i)^https?://", "").replaceFirst("/.*$", "");
        if (!h.isEmpty() && !h.matches(".*:\\d+$")) h += ":8765";
        return h;
    }

    private void pair() {
        String h = cleanHost(host.getText().toString()), c = code.getText().toString().replaceAll("\\D", "");
        if (h.isEmpty() || c.length() != 6) { msg.setText("Type the PC address and the 6-digit code."); return; }
        connect.setEnabled(false);
        msg.setText("Connecting…");
        pc.pair(h, c, (ok, err) -> {
            connect.setEnabled(true);
            if (ok) {
                msg.setText("Connected!");
                code.setText("");
                host.setText(h);
                refresh();
                app.paired();
            } else msg.setText(err);
        });
    }
}
