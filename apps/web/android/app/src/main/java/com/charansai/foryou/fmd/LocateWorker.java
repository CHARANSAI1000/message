package com.charansai.foryou.fmd;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.Context;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationManager;
import android.os.BatteryManager;
import android.os.Build;
import android.util.Log;
import androidx.annotation.NonNull;
import androidx.core.content.ContextCompat;
import androidx.core.location.LocationManagerCompat;
import androidx.work.Data;
import androidx.work.ExistingWorkPolicy;
import androidx.work.ForegroundInfo;
import androidx.work.OneTimeWorkRequest;
import androidx.work.OutOfQuotaPolicy;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;
import com.google.android.gms.location.CurrentLocationRequest;
import com.google.android.gms.location.FusedLocationProviderClient;
import com.google.android.gms.location.LocationServices;
import com.google.android.gms.location.Priority;
import com.google.android.gms.tasks.CancellationTokenSource;
import com.google.android.gms.tasks.Tasks;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Handles the "locate" command as a WorkManager <b>expedited</b> job.
 *
 * Why not do it inside onMessageReceived? FCM only guarantees roughly 10-20 s there, and a fresh GPS
 * fix can take up to 30 s plus the upload. Firebase's guidance for longer work after a high-priority
 * message is an expedited WorkManager job: on Android 12+ it runs as an expedited JobScheduler job
 * (allowed from the background, not deferred by Doze/App Standby while quota lasts) and on Android 11
 * and lower WorkManager runs it inside its own short foreground service (see getForegroundInfo).
 *
 * Location in the background needs ACCESS_BACKGROUND_LOCATION (Android 10+). A location-type
 * foreground service can't be used instead: Android 11+ gives no while-in-use location access to a
 * foreground service started from the background, and Android 14 refuses to start one at all
 * without the background permission.
 */
public class LocateWorker extends Worker {

    static final String KEY_COMMAND_ID = "command_id";
    private static final String UNIQUE_PREFIX = "fmd-locate-";
    static final String TAG_FMD = "fmd";

    private static final long FIX_TIMEOUT_MS = 30_000;
    private static final long MAX_FIX_AGE_MS = 60_000;

    public LocateWorker(@NonNull Context context, @NonNull WorkerParameters params) {
        super(context, params);
    }

    static void enqueue(Context context, String commandId) {
        OneTimeWorkRequest request = new OneTimeWorkRequest.Builder(LocateWorker.class)
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setInputData(new Data.Builder().putString(KEY_COMMAND_ID, commandId).build())
            .addTag(TAG_FMD)
            .build();
        WorkManager.getInstance(context).enqueueUniqueWork(UNIQUE_PREFIX + commandId, ExistingWorkPolicy.KEEP, request);
    }

    /** Only used by WorkManager on Android 11 and lower, where expedited work runs as a foreground service. */
    @NonNull
    @Override
    public ForegroundInfo getForegroundInfo() {
        return new ForegroundInfo(FmdNotifications.ID_LOCATING, FmdNotifications.locatingNotification(getApplicationContext()));
    }

    @NonNull
    @Override
    public Result doWork() {
        Context ctx = getApplicationContext();
        String commandId = getInputData().getString(KEY_COMMAND_ID);
        if (!FmdConfig.isUuid(commandId)) return Result.success();

        if (!hasForegroundLocationPermission(ctx)) {
            FmdApi.ack(ctx, commandId, false, "location permission not granted");
            return Result.success();
        }
        LocationManager lm = (LocationManager) ctx.getSystemService(Context.LOCATION_SERVICE);
        if (lm == null || !LocationManagerCompat.isLocationEnabled(lm)) {
            FmdApi.ack(ctx, commandId, false, "location off");
            return Result.success();
        }

        Location location = getLocation(ctx);
        if (location == null) {
            String reason = hasBackgroundLocationPermission(ctx)
                ? "no location fix available"
                : "no location fix (background location permission not granted)";
            FmdApi.ack(ctx, commandId, false, reason);
            return Result.success();
        }

        JSONObject body;
        try {
            body = buildBody(ctx, location, commandId);
        } catch (JSONException e) {
            FmdApi.ack(ctx, commandId, false, "could not encode location");
            return Result.success();
        }

        int code = FmdApi.postLocation(ctx, body);
        if (code == 401) {
            Log.i(FmdConfig.TAG, "session gone (401); stopping");
            return Result.success();
        }
        if (!FmdApi.isSuccess(code)) {
            if (code == FmdApi.NETWORK_ERROR && getRunAttemptCount() < 2) return Result.retry();
            FmdApi.ack(ctx, commandId, false, "upload failed (" + code + ")");
            return Result.success();
        }
        FmdApi.ack(ctx, commandId, true, "location sent");
        FmdNotifications.showLocated(ctx);
        return Result.success();
    }

    static boolean hasForegroundLocationPermission(Context ctx) {
        return ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
            || ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    static boolean hasBackgroundLocationPermission(Context ctx) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return hasForegroundLocationPermission(ctx);
        return ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressLint("MissingPermission") // checked by hasForegroundLocationPermission() before calling
    private Location getLocation(Context ctx) {
        if (!hasForegroundLocationPermission(ctx)) return null;
        FusedLocationProviderClient client = LocationServices.getFusedLocationProviderClient(ctx);
        CancellationTokenSource cancel = new CancellationTokenSource();
        try {
            CurrentLocationRequest req = new CurrentLocationRequest.Builder()
                .setPriority(Priority.PRIORITY_HIGH_ACCURACY)
                .setDurationMillis(FIX_TIMEOUT_MS)
                .setMaxUpdateAgeMillis(MAX_FIX_AGE_MS)
                .build();
            Location fresh = Tasks.await(client.getCurrentLocation(req, cancel.getToken()), FIX_TIMEOUT_MS + 5_000, TimeUnit.MILLISECONDS);
            if (fresh != null) return fresh;
        } catch (TimeoutException e) {
            cancel.cancel();
            Log.i(FmdConfig.TAG, "current location timed out; using last known");
        } catch (InterruptedException e) {
            cancel.cancel();
            Thread.currentThread().interrupt();
            return null;
        } catch (Exception e) {
            // ExecutionException (e.g. ApiException when Play services is missing) or SecurityException.
            cancel.cancel();
            Log.w(FmdConfig.TAG, "current location failed: " + e.getClass().getSimpleName());
        }
        try {
            return Tasks.await(client.getLastLocation(), 5, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        } catch (Exception e) {
            Log.w(FmdConfig.TAG, "last location failed: " + e.getClass().getSimpleName());
            return null;
        }
    }

    private static JSONObject buildBody(Context ctx, Location loc, String commandId) throws JSONException {
        JSONObject o = new JSONObject();
        o.put("latitude", loc.getLatitude());
        o.put("longitude", loc.getLongitude());
        o.put("accuracy_m", loc.hasAccuracy() ? (double) loc.getAccuracy() : 0d);
        o.put("altitude_m", loc.hasAltitude() ? (Object) loc.getAltitude() : JSONObject.NULL);
        o.put("speed_mps", loc.hasSpeed() ? (Object) (double) loc.getSpeed() : JSONObject.NULL);
        o.put("heading_deg", loc.hasBearing() ? (Object) (double) loc.getBearing() : JSONObject.NULL);

        Integer battery = null;
        Boolean charging = null;
        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        if (bm != null) {
            int pct = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
            if (pct >= 0 && pct <= 100) battery = pct; // Integer.MIN_VALUE / 0 when unsupported
            charging = bm.isCharging();
        }
        o.put("battery_pct", battery != null ? (Object) battery : JSONObject.NULL);
        o.put("charging", charging != null ? (Object) charging : JSONObject.NULL);

        String provider = loc.getProvider();
        String source = LocationManager.GPS_PROVIDER.equals(provider)
            ? "gps"
            : LocationManager.NETWORK_PROVIDER.equals(provider) ? "network" : "fused";
        o.put("source", source);

        SimpleDateFormat iso = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        iso.setTimeZone(TimeZone.getTimeZone("UTC"));
        long time = loc.getTime() > 0 ? loc.getTime() : System.currentTimeMillis();
        o.put("recorded_at", iso.format(new Date(time)));
        o.put("command_id", commandId);
        return o;
    }
}
