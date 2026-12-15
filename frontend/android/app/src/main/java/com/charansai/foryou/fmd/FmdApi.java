package com.charansai.foryou.fmd;

import android.content.Context;
import android.util.Log;
import android.webkit.CookieManager;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Minimal HTTPS client for /api/v1/devices/self/... using the WebView's session cookie.
 * Never logs the cookie or request bodies (they contain coordinates).
 */
final class FmdApi {

    /** No request was made: no https server URL, or no session cookie. */
    static final int NOT_SENT = -1;
    /** The request failed at the network level (timeout, DNS, TLS...). */
    static final int NETWORK_ERROR = -2;

    private static final int TIMEOUT_MS = 10_000;

    private FmdApi() {}

    static int postLocation(Context context, JSONObject body) {
        return post(context, "/api/v1/devices/self/location", body);
    }

    static int ack(Context context, String commandId, boolean completed, String detail) {
        if (!FmdConfig.isUuid(commandId)) return NOT_SENT;
        JSONObject body = new JSONObject();
        try {
            body.put("status", completed ? "completed" : "failed");
            String d = detail == null ? "" : detail;
            body.put("detail", d.length() > 200 ? d.substring(0, 200) : d);
        } catch (JSONException e) {
            return NOT_SENT;
        }
        int code = post(context, "/api/v1/devices/self/commands/" + commandId + "/ack", body);
        Log.i(FmdConfig.TAG, "ack " + (completed ? "completed" : "failed") + " -> " + code);
        return code;
    }

    static boolean isSuccess(int code) {
        return code >= 200 && code < 300;
    }

    private static int post(Context context, String path, JSONObject body) {
        String serverUrl = FmdConfig.serverUrl(context);
        if (serverUrl == null) return NOT_SENT;

        String cookie;
        try {
            cookie = CookieManager.getInstance().getCookie(serverUrl);
        } catch (Throwable t) {
            // WebView missing/updating on this device.
            Log.w(FmdConfig.TAG, "CookieManager unavailable: " + t.getClass().getSimpleName());
            return NOT_SENT;
        }
        if (cookie == null || cookie.isEmpty()) return 401; // signed out: treat like an expired session

        HttpURLConnection conn = null;
        try {
            URL url = new URL(serverUrl + path);
            if (!"https".equalsIgnoreCase(url.getProtocol())) return NOT_SENT;
            conn = (HttpURLConnection) url.openConnection();
            if (!(conn instanceof HttpsURLConnection)) return NOT_SENT;
            conn.setConnectTimeout(TIMEOUT_MS);
            conn.setReadTimeout(TIMEOUT_MS);
            conn.setUseCaches(false);
            // Never follow redirects: the cookie must only ever go to the configured origin.
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Cookie", cookie);
            conn.setRequestProperty("X-Requested-With", "fetch");
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("Accept", "application/json");
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(bytes);
            }
            int code = conn.getResponseCode();
            drain(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return code;
        } catch (IOException e) {
            Log.w(FmdConfig.TAG, "POST failed: " + e.getClass().getSimpleName());
            return NETWORK_ERROR;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static void drain(InputStream in) {
        if (in == null) return;
        try (InputStream s = in) {
            byte[] buf = new byte[1024];
            while (s.read(buf) != -1) {
                // discard
            }
        } catch (IOException ignored) {
            // response body is not needed
        }
    }
}
