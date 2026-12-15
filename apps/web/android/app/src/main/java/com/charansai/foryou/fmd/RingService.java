package com.charansai.foryou.fmd;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationAttributes;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.util.Log;
import androidx.annotation.Nullable;
import androidx.core.app.NotificationCompat;
import com.charansai.foryou.R;

/**
 * Rings the device loudly on the ALARM stream (audible on silent/vibrate) with vibration, as a
 * foreground service of type mediaPlayback so the process isn't frozen or killed while ringing.
 *
 * Started from the FCM handler with startForegroundService(): a high-priority FCM message is one of
 * the documented exemptions that allow starting a foreground service from the background (Android 12+).
 */
public class RingService extends Service {

    static final String ACTION_START = "com.charansai.foryou.fmd.RING_START";
    static final String ACTION_STOP = "com.charansai.foryou.fmd.RING_STOP";
    static final String EXTRA_SECONDS = "seconds";

    static final int DEFAULT_SECONDS = 30;
    static final int MAX_SECONDS = 120;

    private static volatile boolean ringing = false;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable timeout = this::stopRingingAndSelf;
    private MediaPlayer player;
    private Vibrator vibrator;
    private int previousAlarmVolume = -1;

    /** Starts ringing. Throws if Android refuses the foreground-service start (caller acks failed). */
    static void start(Context context, int seconds) {
        Intent intent = new Intent(context, RingService.class).setAction(ACTION_START).putExtra(EXTRA_SECONDS, seconds);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.startForegroundService(intent);
        } else {
            context.startService(intent);
        }
    }

    /** Stops ringing if it's running. Safe to call any time. */
    static void stop(Context context) {
        if (!ringing) return;
        try {
            context.startService(new Intent(context, RingService.class).setAction(ACTION_STOP));
        } catch (RuntimeException e) {
            // A running foreground service makes the app count as foreground, so this shouldn't happen.
            Log.w(FmdConfig.TAG, "stop ring failed: " + e.getClass().getSimpleName());
        }
    }

    static boolean isRinging() {
        return ringing;
    }

    static int clampSeconds(String raw) {
        int s = DEFAULT_SECONDS;
        if (raw != null) {
            try {
                s = Integer.parseInt(raw.trim());
            } catch (NumberFormatException ignored) {
                s = DEFAULT_SECONDS;
            }
        }
        if (s <= 0) s = DEFAULT_SECONDS;
        return Math.min(s, MAX_SECONDS);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;
        if (ACTION_STOP.equals(action)) {
            if (!ringing) {
                // Started only to deliver STOP (e.g. stale notification action): nothing to do.
                stopSelf();
                return START_NOT_STICKY;
            }
            stopRingingAndSelf();
            return START_NOT_STICKY;
        }

        int seconds = intent != null ? intent.getIntExtra(EXTRA_SECONDS, DEFAULT_SECONDS) : DEFAULT_SECONDS;
        if (seconds <= 0) seconds = DEFAULT_SECONDS;
        seconds = Math.min(seconds, MAX_SECONDS);

        // Must call startForeground() promptly after startForegroundService().
        try {
            Notification n = buildNotification();
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(FmdNotifications.ID_RING, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(FmdNotifications.ID_RING, n);
            }
        } catch (RuntimeException e) {
            // ForegroundServiceStartNotAllowedException (12+) / SecurityException (14+ missing type permission).
            Log.w(FmdConfig.TAG, "startForeground failed: " + e.getClass().getSimpleName());
            stopSelf();
            return START_NOT_STICKY;
        }

        if (!ringing) {
            ringing = true;
            startSound();
            startVibration();
        } // already ringing: just restart the timer below
        handler.removeCallbacks(timeout);
        handler.postDelayed(timeout, seconds * 1000L);
        return START_NOT_STICKY;
    }

    private Notification buildNotification() {
        FmdNotifications.ensureChannels(this);
        Intent stopIntent = new Intent(this, RingService.class).setAction(ACTION_STOP);
        PendingIntent stopPending = PendingIntent.getService(
            this,
            1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        PendingIntent open = FmdNotifications.openAppIntent(this, FmdNotifications.ID_RING);

        NotificationCompat.Builder b = new NotificationCompat.Builder(this, FmdNotifications.CHANNEL_RING)
            .setSmallIcon(R.drawable.ic_stat_fmd)
            .setContentTitle("Find My Device")
            .setContentText("This device is being rung from your ForYou account")
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setContentIntent(open)
            // Swiping the notification away (allowed on Android 14+) also stops the ringing.
            .setDeleteIntent(stopPending)
            .addAction(0, "Stop", stopPending);

        if (canUseFullScreenIntent()) {
            b.setFullScreenIntent(open, true);
        }
        return b.build();
    }

    private boolean canUseFullScreenIntent() {
        if (Build.VERSION.SDK_INT < 34) return true; // USE_FULL_SCREEN_INTENT is install-time before Android 14
        NotificationManager nm = getSystemService(NotificationManager.class);
        return nm != null && nm.canUseFullScreenIntent();
    }

    private void startSound() {
        AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            try {
                previousAlarmVolume = am.getStreamVolume(AudioManager.STREAM_ALARM);
                am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0);
            } catch (RuntimeException e) {
                // SecurityException in some Do Not Disturb configurations: ring at the current volume.
                previousAlarmVolume = -1;
            }
        }

        AudioAttributes attrs = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build();

        Uri appRingtone = Uri.parse(ContentResolver.SCHEME_ANDROID_RESOURCE + "://" + getPackageName() + "/" + R.raw.ringtone);
        Uri[] candidates = new Uri[] {
            appRingtone,
            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
        };
        for (Uri uri : candidates) {
            if (uri == null) continue;
            MediaPlayer mp = new MediaPlayer();
            try {
                mp.setAudioAttributes(attrs);
                mp.setWakeMode(getApplicationContext(), PowerManager.PARTIAL_WAKE_LOCK);
                mp.setDataSource(this, uri);
                mp.setLooping(true);
                mp.prepare();
                mp.start();
                player = mp;
                return;
            } catch (Exception e) {
                Log.w(FmdConfig.TAG, "ring source failed: " + e.getClass().getSimpleName());
                mp.release();
            }
        }
    }

    @SuppressWarnings("deprecation")
    private void startVibration() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                VibratorManager vm = (VibratorManager) getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                vibrator = vm != null ? vm.getDefaultVibrator() : null;
            } else {
                vibrator = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            }
            if (vibrator == null || !vibrator.hasVibrator()) return;
            long[] pattern = new long[] { 0, 800, 600 };
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                vibrator.vibrate(
                    VibrationEffect.createWaveform(pattern, 0),
                    VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM)
                );
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(
                    VibrationEffect.createWaveform(pattern, 0),
                    new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build()
                );
            } else {
                vibrator.vibrate(pattern, 0);
            }
        } catch (RuntimeException e) {
            Log.w(FmdConfig.TAG, "vibrate failed: " + e.getClass().getSimpleName());
        }
    }

    private void releaseAll() {
        handler.removeCallbacks(timeout);
        if (player != null) {
            try {
                player.stop();
            } catch (IllegalStateException ignored) {
                // already stopped
            }
            player.release();
            player = null;
        }
        if (vibrator != null) {
            vibrator.cancel();
            vibrator = null;
        }
        if (previousAlarmVolume >= 0) {
            AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                try {
                    am.setStreamVolume(AudioManager.STREAM_ALARM, previousAlarmVolume, 0);
                } catch (RuntimeException ignored) {
                    // leave the volume as it is
                }
            }
            previousAlarmVolume = -1;
        }
        ringing = false;
    }

    private void stopRingingAndSelf() {
        releaseAll();
        stopForeground(STOP_FOREGROUND_REMOVE); // API 24+, equal to minSdk
        stopSelf();
    }

    @Override
    public void onDestroy() {
        releaseAll();
        super.onDestroy();
    }

    @Nullable
    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
