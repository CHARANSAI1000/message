package com.charansai.foryou.fmd;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.webkit.CookieManager;
import androidx.core.app.NotificationManagerCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

/**
 * JS bridge for Find My Device permissions and controls (see src/services/findMyDeviceNative.ts).
 * Permission strings are 'granted' | 'denied' | 'prompt'.
 */
@CapacitorPlugin(
    name = "FindMyDevice",
    permissions = {
        @Permission(
            alias = FindMyDevicePlugin.ALIAS_LOCATION,
            strings = { Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION }
        ),
        @Permission(alias = FindMyDevicePlugin.ALIAS_BACKGROUND, strings = { Manifest.permission.ACCESS_BACKGROUND_LOCATION }),
        @Permission(alias = FindMyDevicePlugin.ALIAS_NOTIFICATIONS, strings = { Manifest.permission.POST_NOTIFICATIONS }),
    }
)
public class FindMyDevicePlugin extends Plugin {

    static final String ALIAS_LOCATION = "location";
    static final String ALIAS_BACKGROUND = "backgroundLocation";
    static final String ALIAS_NOTIFICATIONS = "notifications";

    @Override
    public void load() {
        FmdNotifications.ensureChannels(getContext());
    }

    @Override
    protected void handleOnPause() {
        super.handleOnPause();
        // Persist the session cookie so the FCM handler can read it after the process is killed.
        try {
            CookieManager.getInstance().flush();
        } catch (Throwable ignored) {
            // WebView unavailable
        }
    }

    @PluginMethod
    public void getPermissionStatus(PluginCall call) {
        call.resolve(status());
    }

    @PluginMethod
    public void requestForegroundPermission(PluginCall call) {
        if (LocateWorker.hasForegroundLocationPermission(getContext())) {
            call.resolve(status());
            return;
        }
        requestPermissionForAlias(ALIAS_LOCATION, call, "permissionCallback");
    }

    /**
     * Android 10: shows the "Allow all the time" choice. Android 11+: the system opens the app's
     * location-permission settings page instead of a dialog; the call resolves when the user returns.
     * Must be called after foreground location is granted.
     */
    @PluginMethod
    public void requestBackgroundPermission(PluginCall call) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q || LocateWorker.hasBackgroundLocationPermission(getContext())) {
            call.resolve(status());
            return;
        }
        if (!LocateWorker.hasForegroundLocationPermission(getContext())) {
            call.reject("Grant foreground location first", "FOREGROUND_REQUIRED");
            return;
        }
        requestPermissionForAlias(ALIAS_BACKGROUND, call, "permissionCallback");
    }

    @PluginMethod
    public void requestNotificationPermission(PluginCall call) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || NotificationManagerCompat.from(getContext()).areNotificationsEnabled()) {
            call.resolve(status());
            return;
        }
        requestPermissionForAlias(ALIAS_NOTIFICATIONS, call, "permissionCallback");
    }

    /** Opens this app's system settings page (for permissions the user has permanently denied). */
    @PluginMethod
    public void openAppSettings(PluginCall call) {
        Intent intent = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getContext().getPackageName(), null))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        getContext().startActivity(intent);
        call.resolve();
    }

    @PermissionCallback
    private void permissionCallback(PluginCall call) {
        call.resolve(status());
    }

    @PluginMethod
    public void getDeviceInfo(PluginCall call) {
        JSObject r = new JSObject();
        r.put("manufacturer", Build.MANUFACTURER);
        r.put("model", Build.MODEL);
        r.put("osVersion", Build.VERSION.RELEASE);
        r.put("appVersion", appVersion());
        call.resolve(r);
    }

    @PluginMethod
    public void stopRinging(PluginCall call) {
        RingService.stop(getContext());
        call.resolve();
    }

    @PluginMethod
    public void isRinging(PluginCall call) {
        JSObject r = new JSObject();
        r.put("ringing", RingService.isRinging());
        call.resolve(r);
    }

    @PluginMethod
    public void clearLostModeNotification(PluginCall call) {
        FmdNotifications.clearLostMode(getContext());
        call.resolve();
    }

    private JSObject status() {
        JSObject r = new JSObject();
        boolean fg = LocateWorker.hasForegroundLocationPermission(getContext());
        r.put("foreground", fg ? "granted" : simplify(getPermissionState(ALIAS_LOCATION)));
        r.put("precise", hasFine());
        String bg;
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            bg = fg ? "granted" : "prompt"; // no separate background permission before Android 10
        } else if (LocateWorker.hasBackgroundLocationPermission(getContext())) {
            bg = "granted";
        } else {
            bg = simplify(getPermissionState(ALIAS_BACKGROUND));
        }
        r.put("background", bg);
        String notif;
        if (NotificationManagerCompat.from(getContext()).areNotificationsEnabled()) {
            notif = "granted";
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            notif = simplify(getPermissionState(ALIAS_NOTIFICATIONS));
        } else {
            notif = "denied"; // turned off in system settings
        }
        r.put("notifications", notif);
        return r;
    }

    private boolean hasFine() {
        return androidx.core.content.ContextCompat.checkSelfPermission(getContext(), Manifest.permission.ACCESS_FINE_LOCATION)
            == PackageManager.PERMISSION_GRANTED;
    }

    private static String simplify(PermissionState state) {
        if (state == PermissionState.GRANTED) return "granted";
        if (state == PermissionState.DENIED) return "denied";
        return "prompt"; // PROMPT and PROMPT_WITH_RATIONALE (and null)
    }

    @SuppressWarnings("deprecation")
    private String appVersion() {
        try {
            PackageInfo info = getContext().getPackageManager().getPackageInfo(getContext().getPackageName(), 0);
            return info.versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return null;
        }
    }
}
