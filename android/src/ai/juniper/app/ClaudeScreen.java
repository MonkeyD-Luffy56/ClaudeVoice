package ai.juniper.app;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import static ai.juniper.app.Ui.*;

/** Your Claude account inside Juniper's app (claude.ai's mobile site, signed in once, kept signed in).
 *  This view has no bridge to the app: the page can't reach Juniper, your PC or the phone. Only claude.ai and
 *  Anthropic's sign-in pages open here; every other link opens in your browser. */
final class ClaudeScreen extends LinearLayout {
    static final String HOME = "https://claude.ai/";
    private final MainActivity app;
    private WebView web;
    private final ProgressBar bar;
    private final TextView title;
    private ValueCallback<Uri[]> picking;
    private PermissionRequest wantsMic;
    private String pending;

    ClaudeScreen(MainActivity a) {
        super(a);
        app = a;
        setOrientation(VERTICAL);
        LinearLayout tools = hbox(a);
        tools.setPadding(dp(a, 4), dp(a, 2), dp(a, 4), dp(a, 2));
        tools.addView(tool(R.drawable.ic_back, "Back", v -> { if (web != null && web.canGoBack()) web.goBack(); }));
        title = text(a, "Claude", 15, TEXT, true);
        title.setSingleLine(true);
        title.setPadding(dp(a, 6), 0, 0, 0);
        tools.addView(title, new LayoutParams(0, -2, 1));
        tools.addView(tool(R.drawable.ic_toj, "Send selected text to Juniper", v -> selectionToJuniper()));
        tools.addView(tool(R.drawable.ic_open, "Open in the Claude app", v -> app.handOff("")));
        tools.addView(tool(R.drawable.ic_reload, "Reload", v -> { if (web != null) web.reload(); }));
        addView(tools);
        bar = new ProgressBar(a, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        bar.setVisibility(GONE);
        addView(bar, new LayoutParams(-1, dp(a, 3)));
    }

    private ImageButton tool(int icon, String what, View.OnClickListener on) {
        ImageButton b = new ImageButton(app);
        b.setImageResource(icon);
        b.setColorFilter(DIM);
        b.setContentDescription(what);
        b.setOnLongClickListener(v -> { Toast.makeText(app, what, Toast.LENGTH_SHORT).show(); return true; });
        b.setOnClickListener(on);
        pressable(b, 0, dp(app, 20));
        b.setLayoutParams(new LayoutParams(dp(app, 44), dp(app, 44)));
        return b;
    }

    static boolean allowedHere(Uri u) {
        if (u == null || !"https".equals(u.getScheme()) || u.getHost() == null) return false;
        String h = u.getHost();
        return h.equals("claude.ai") || h.endsWith(".claude.ai") || h.equals("anthropic.com") || h.endsWith(".anthropic.com")
                || h.equals("challenges.cloudflare.com");
    }

    /** Built the first time you open the tab, so the app stays light until then. */
    private void build() {
        web = new WebView(app);
        web.setBackgroundColor(BG);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportMultipleWindows(false);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (allowedHere(u)) return false;
                String h = u.getHost() == null ? "" : u.getHost();
                if (h.endsWith("accounts.google.com") || h.endsWith("appleid.apple.com")) {
                    Toast.makeText(app, "Google and Apple sign-in don't work inside apps. Use \u201cContinue with email\u201d.",
                            Toast.LENGTH_LONG).show();
                    return true;
                }
                try { app.startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;
            }

            @Override public void onPageStarted(WebView v, String url, Bitmap icon) { bar.setVisibility(VISIBLE); }

            @Override public void onPageFinished(WebView v, String url) {
                bar.setVisibility(GONE);
                CookieManager.getInstance().flush();  // stay signed in
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView v, int p) { bar.setProgress(p); }

            @Override public void onReceivedTitle(WebView v, String t) { title.setText(t == null || t.isEmpty() ? "Claude" : t); }

            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (picking != null) picking.onReceiveValue(null);
                picking = cb;
                try { app.startActivityForResult(p.createIntent(), MainActivity.PICK_FILE); }
                catch (Exception e) { picking = null; return false; }
                return true;
            }

            @Override
            public void onPermissionRequest(PermissionRequest r) {
                boolean claude = allowedHere(r.getOrigin());
                boolean onlyMic = r.getResources().length == 1 && PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r.getResources()[0]);
                if (!claude || !onlyMic) { r.deny(); return; }
                if (app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) r.grant(r.getResources());
                else { wantsMic = r; app.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MainActivity.MIC_FOR_CLAUDE); }
            }
        });
        addView(web, new LayoutParams(-1, 0, 1));
    }

    void shown() {
        if (web == null) { build(); web.loadUrl(pending != null ? pending : HOME); pending = null; }
        else if (pending != null) { web.loadUrl(pending); pending = null; }
    }

    /** Open Claude with a message typed in (you press send there). */
    void ask(String text) {
        pending = text == null || text.isEmpty() ? null : HOME + "new?q=" + Uri.encode(text);
        if (web != null && pending != null) { web.loadUrl(pending); pending = null; }
    }

    boolean back() {
        if (web != null && web.canGoBack()) { web.goBack(); return true; }
        return false;
    }

    private void selectionToJuniper() {
        if (web == null) return;
        web.evaluateJavascript("(function(){return String(window.getSelection()||'')})()", v -> {
            String t = v == null ? "" : v;
            try { t = new org.json.JSONArray("[" + t + "]").getString(0); } catch (Exception e) { t = ""; }
            if (t.trim().isEmpty()) {
                Toast.makeText(app, "Long-press to select some of Claude's answer first, then tap this.", Toast.LENGTH_LONG).show();
                return;
            }
            app.toJuniper("From Claude:\n" + t.trim());
        });
    }

    void picked(Uri[] files) {
        if (picking != null) picking.onReceiveValue(files);
        picking = null;
    }

    void micAnswer(boolean ok) {
        if (wantsMic != null) { if (ok) wantsMic.grant(wantsMic.getResources()); else wantsMic.deny(); }
        wantsMic = null;
    }

    void pause() { if (web != null) { web.onPause(); CookieManager.getInstance().flush(); } }
    void resume() { if (web != null) web.onResume(); }

}
