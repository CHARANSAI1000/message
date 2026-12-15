package com.charansai.foryou.fmd;

import android.app.ActivityManager;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.util.Log;
import android.webkit.CookieManager;
import android.webkit.WebStorage;
import androidx.work.WorkManager;
import java.io.File;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Remote "wipe": erases THIS APP's data (WebView IndexedDB with the encryption keys, local/session
 * storage, service workers, cookies incl. the session, caches) — not the whole phone. A factory reset
 * would need Device Admin / a Device Policy Controller, which Play policy restricts.
 */
final class AppWiper {

    private AppWiper() {}

    static void wipe(Context context) {
        Context app = context.getApplicationContext();
        Log.i(FmdConfig.TAG, "wipe requested");
        RingService.stop(app);

        // 1. Best effort through the WebView APIs, on the main thread (WebView's threading requirement).
        CountDownLatch done = new CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                WebStorage.getInstance().deleteAllData();
            } catch (Throwable t) {
                Log.w(FmdConfig.TAG, "WebStorage wipe failed: " + t.getClass().getSimpleName());
            }
            try {
                CookieManager cm = CookieManager.getInstance();
                cm.removeAllCookies(null);
                cm.flush();
            } catch (Throwable t) {
                Log.w(FmdConfig.TAG, "cookie wipe failed: " + t.getClass().getSimpleName());
            }
            done.countDown();
        });
        try {
            done.await(5, TimeUnit.SECONDS);
            // removeAllCookies/deleteAllData complete asynchronously; give them a moment.
            Thread.sleep(500);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }

        try {
            WorkManager.getInstance(app).cancelAllWorkByTag(LocateWorker.TAG_FMD);
        } catch (Throwable ignored) {
            // not initialised: nothing queued
        }

        // 2. Equivalent of Settings > Apps > ForYou > Clear storage: erases all private data
        //    (incl. app_webview, caches, shared prefs, FCM registration), revokes runtime permissions,
        //    clears notifications and kills the process (so in-memory keys are gone too).
        try {
            ActivityManager am = (ActivityManager) app.getSystemService(Context.ACTIVITY_SERVICE);
            if (am != null && am.clearApplicationUserData()) {
                return; // the process is killed by the system shortly after this returns
            }
        } catch (Throwable t) {
            Log.w(FmdConfig.TAG, "clearApplicationUserData failed: " + t.getClass().getSimpleName());
        }

        // 3. Fallback: delete the WebView data directories and caches ourselves, then kill the process.
        FmdNotifications.cancel(app, FmdNotifications.ID_LOST);
        FmdConfig.clearState(app);
        deleteRecursively(app.getCacheDir());
        deleteRecursively(app.getCodeCacheDir());
        File dataDir = app.getDataDir();
        File[] children = dataDir != null ? dataDir.listFiles() : null;
        if (children != null) {
            for (File f : children) {
                String name = f.getName();
                // WebView keeps cookies, IndexedDB, Local Storage, Service Worker caches etc. under app_webview*.
                if (name.startsWith("app_webview") || name.equals("app_textures")) {
                    deleteRecursively(f);
                }
            }
        }
        // Killing the process drops anything the WebView still holds in memory (incl. decrypted keys)
        // and stops it from writing data back to the deleted files.
        Process.killProcess(Process.myPid());
    }

    private static void deleteRecursively(File f) {
        if (f == null || !f.exists()) return;
        File[] kids = f.isDirectory() ? f.listFiles() : null;
        if (kids != null) {
            for (File k : kids) deleteRecursively(k);
        }
        if (!f.delete()) {
            Log.w(FmdConfig.TAG, "could not delete an item during wipe");
        }
    }
}
