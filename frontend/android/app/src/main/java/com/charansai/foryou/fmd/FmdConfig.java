package com.charansai.foryou.fmd;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.regex.Pattern;
import org.json.JSONObject;

/** Shared configuration for Find My Device: the server URL, id validation and duplicate detection. */
final class FmdConfig {

    static final String TAG = "FindMyDevice";

    private static final Pattern UUID_PATTERN = Pattern.compile(
        "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    );
    private static final String PREFS = "fmd_state";
    private static final String KEY_RECENT_COMMANDS = "recent_command_ids";
    private static final int MAX_RECENT = 25;

    private static volatile String cachedServerUrl;
    private static volatile boolean serverUrlLoaded;

    private FmdConfig() {}

    /**
     * The hosted site's origin (server.url from the capacitor.config.json that `npx cap sync` copies
     * into the app's assets), without a trailing slash. Returns null when it's missing or not https —
     * callers must then refuse to send anything.
     */
    static String serverUrl(Context context) {
        if (serverUrlLoaded) return cachedServerUrl;
        String url = null;
        try (InputStream in = context.getAssets().open("capacitor.config.json")) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
            JSONObject config = new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
            JSONObject server = config.optJSONObject("server");
            if (server != null) url = server.optString("url", null);
        } catch (Exception e) {
            Log.w(TAG, "Could not read capacitor.config.json: " + e.getClass().getSimpleName());
        }
        if (url != null) {
            url = url.trim();
            while (url.endsWith("/")) url = url.substring(0, url.length() - 1);
            if (!url.toLowerCase(java.util.Locale.ROOT).startsWith("https://")) {
                Log.w(TAG, "server.url is not https; Find My Device network calls are disabled");
                url = null;
            }
        }
        cachedServerUrl = url;
        serverUrlLoaded = true;
        return url;
    }

    static boolean isUuid(String value) {
        return value != null && UUID_PATTERN.matcher(value).matches();
    }

    /**
     * FCM can deliver the same message twice. Returns true the first time a command id is seen and
     * remembers the last few ids so a duplicate isn't executed again.
     */
    static synchronized boolean markCommandSeen(Context context, String commandId) {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String stored = prefs.getString(KEY_RECENT_COMMANDS, "");
        List<String> ids = new ArrayList<>();
        if (stored != null && !stored.isEmpty()) ids.addAll(Arrays.asList(stored.split(",")));
        if (ids.contains(commandId)) return false;
        ids.add(commandId);
        while (ids.size() > MAX_RECENT) ids.remove(0);
        prefs.edit().putString(KEY_RECENT_COMMANDS, String.join(",", ids)).apply();
        return true;
    }

    static void clearState(Context context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().commit();
    }
}
