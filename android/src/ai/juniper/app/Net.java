package ai.juniper.app;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** Talks to JuniperAI on the PC. The PC makes its own certificate, so the phone trusts exactly the one
 *  it saw when you paired (its SHA-256 is kept), and nothing else: another device on the Wi-Fi can't stand in. */
final class Net {
    static final class Reply {
        final int status;
        final String type;
        final byte[] body;
        Reply(int status, String type, byte[] body) { this.status = status; this.type = type; this.body = body; }
    }

    static final class PinMismatch extends Exception {
        PinMismatch() { super("pin"); }
    }

    private final SharedPreferences prefs;

    Net(Context c) { prefs = c.getSharedPreferences("pc", Context.MODE_PRIVATE); }

    String host() { return prefs.getString("host", ""); }
    String token() { return prefs.getString("token", ""); }
    boolean paired() { return !token().isEmpty() && !prefs.getString("pin", "").isEmpty(); }

    void forget() { prefs.edit().clear().apply(); }

    static String hex(byte[] b) {
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x));
        return s.toString();
    }

    /** Pair with the 6-digit code shown on the PC; trusts the certificate seen now. */
    String pair(String host, String code) throws Exception {
        final String[] seen = {""};
        String body = "{\"code\":\"" + code.replaceAll("[^0-9]", "") + "\"}";
        Reply r = send(host, "", null, seen, "POST", "/api/pair", body.getBytes("UTF-8"), "application/json");
        String text = new String(r.body, "UTF-8");
        if (r.status != 200) {
            org.json.JSONObject o = new org.json.JSONObject(text);
            throw new Exception(o.optString("error", "The PC said no (" + r.status + ")"));
        }
        String tok = new org.json.JSONObject(text).getString("token");
        prefs.edit().putString("host", host).putString("token", tok).putString("pin", seen[0]).apply();
        return tok;
    }

    Reply call(String method, String path, byte[] body, String type) throws Exception {
        if (!paired()) throw new Exception("not paired");
        return send(host(), token(), prefs.getString("pin", ""), null, method, path, body, type);
    }

    private static Reply send(String host, String token, final String pin, final String[] seen, String method,
                              String path, byte[] body, String type) throws Exception {
        URL url = new URL("https://" + host + path);
        HttpsURLConnection c = (HttpsURLConnection) url.openConnection();
        X509TrustManager tm = new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] chain, String a) throws CertificateException {
                throw new CertificateException("no");
            }
            public void checkServerTrusted(X509Certificate[] chain, String a) throws CertificateException {
                try {
                    String got = hex(MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded()));
                    if (seen != null) { seen[0] = got; return; }  // pairing: remember this one
                    if (pin == null || !pin.equals(got)) throw new CertificateException("pin");
                } catch (java.security.NoSuchAlgorithmException e) { throw new CertificateException(e); }
            }
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        };
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, new TrustManager[]{tm}, null);
        c.setSSLSocketFactory(ctx.getSocketFactory());
        c.setHostnameVerifier((h, s) -> true);  // the pinned certificate is what's checked
        c.setConnectTimeout(4000);
        c.setReadTimeout(path.startsWith("/api/tts") || path.equals("/api/voice") ? 60000 : 20000);
        c.setRequestMethod(method);
        if (!token.isEmpty()) c.setRequestProperty("X-Token", token);
        try {
            if (body != null) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", type == null ? "application/octet-stream" : type);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream o = c.getOutputStream()) { o.write(body); }
            }
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            if (in != null) {
                byte[] b = new byte[16384];
                int n;
                while ((n = in.read(b)) > 0) buf.write(b, 0, n);
                in.close();
            }
            String t = c.getContentType();
            return new Reply(status, t == null ? "" : t, buf.toByteArray());
        } catch (javax.net.ssl.SSLHandshakeException e) {
            if (String.valueOf(e.getMessage()).contains("pin") || e.getCause() instanceof CertificateException)
                throw new PinMismatch();
            throw e;
        } finally {
            c.disconnect();
        }
    }

}
