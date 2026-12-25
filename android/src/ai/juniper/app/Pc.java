package ai.juniper.app;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** JuniperAI on your PC, seen from the phone: calls run in the background, answers come back on the screen thread. */
final class Pc {
    enum State { UNPAIRED, ONLINE, OFFLINE, CERT_CHANGED, LOGGED_OUT }

    interface Done<T> { void got(T value, String error); }  // error null on success
    interface Watch { void changed(State s); }

    final Net net;
    private final ExecutorService pool = Executors.newFixedThreadPool(3);
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ArrayList<Watch> watchers = new ArrayList<>();
    volatile State state;

    Pc(Context c) {
        net = new Net(c);
        state = net.paired() ? State.OFFLINE : State.UNPAIRED;
    }

    void watch(Watch w) { watchers.add(w); w.changed(state); }

    private void set(State s) {
        if (s == state) return;
        state = s;
        main.post(() -> { for (Watch w : watchers) w.changed(s); });
    }

    boolean online() { return state == State.ONLINE; }

    /** A JSON call; the reply's JSON (or an error: "offline", "pin", "unpaired", or the PC's own message). */
    void json(String method, String path, JSONObject body, Done<JSONObject> done) {
        pool.execute(() -> {
            JSONObject out = null;
            String err = null;
            try {
                Net.Reply r = net.call(method, path, body == null ? null : body.toString().getBytes("UTF-8"), "application/json");
                if (r.status == 401) { set(State.LOGGED_OUT); err = "unpaired"; }
                else {
                    set(State.ONLINE);
                    out = new JSONObject(new String(r.body, "UTF-8"));
                    if (out.has("error") && r.status >= 400) err = out.optString("error");
                }
            } catch (Net.PinMismatch e) {
                set(State.CERT_CHANGED); err = "pin";
            } catch (Exception e) {
                if (net.paired()) set(State.OFFLINE); else set(State.UNPAIRED);
                err = "offline";
            }
            final JSONObject o = out;
            final String e2 = err;
            main.post(() -> done.got(o, e2));
        });
    }

    /** Raw bytes (audio) from a GET, with its type as the error-free second value. */
    void bytes(String path, Done<Net.Reply> done) {
        pool.execute(() -> {
            Net.Reply r = null;
            String err = null;
            try {
                r = net.call("GET", path, null, null);
                set(State.ONLINE);
                if (r.status != 200) err = "status " + r.status;
            } catch (Exception e) {
                err = "offline";
            }
            final Net.Reply rr = r;
            final String e2 = err;
            main.post(() -> done.got(rr, e2));
        });
    }

    void upload(String path, byte[] data, String type, Done<JSONObject> done) {
        pool.execute(() -> {
            JSONObject out = null;
            String err = null;
            try {
                Net.Reply r = net.call("POST", path, data, type);
                set(State.ONLINE);
                out = new JSONObject(new String(r.body, "UTF-8"));
            } catch (Net.PinMismatch e) {
                set(State.CERT_CHANGED); err = "pin";
            } catch (Exception e) {
                set(State.OFFLINE); err = "offline";
            }
            final JSONObject o = out;
            final String e2 = err;
            main.post(() -> done.got(o, e2));
        });
    }

    void pair(String host, String code, Done<Boolean> done) {
        pool.execute(() -> {
            String err = null;
            try {
                net.pair(host, code);
                set(State.ONLINE);
            } catch (java.io.IOException e) {
                err = "Couldn't reach the PC at that address. Is JuniperAI running, and is the phone on the same Wi-Fi?";
            } catch (Exception e) {
                err = e.getMessage() == null ? "Couldn't connect." : e.getMessage();
            }
            final String e2 = err;
            main.post(() -> done.got(e2 == null, e2));
        });
    }

    void forget() { net.forget(); set(State.UNPAIRED); }

    void ping() {
        if (!net.paired()) { set(State.UNPAIRED); return; }
        json("GET", "/api/hello", null, (o, e) -> { });
    }

    void post(Runnable r, long ms) { main.postDelayed(r, ms); }
}
