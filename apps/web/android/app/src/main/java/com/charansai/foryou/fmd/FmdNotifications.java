package com.charansai.foryou.fmd;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import com.charansai.foryou.MainActivity;
import com.charansai.foryou.R;

/** Notification channels and the non-ringing Find My Device notifications. */
final class FmdNotifications {

    static final String CHANNEL_RING = "fmd_ring";
    static final String CHANNEL_LOST = "fmd_lost";
    static final String CHANNEL_INFO = "fmd_info";

    static final int ID_RING = 7101;
    static final int ID_LOST = 7102;
    static final int ID_LOCATED = 7103;
    static final int ID_LOCATING = 7104;

    private FmdNotifications() {}

    static void ensureChannels(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        if (nm == null) return;

        NotificationChannel ring = new NotificationChannel(CHANNEL_RING, "Find My Device: ringing", NotificationManager.IMPORTANCE_HIGH);
        ring.setDescription("Shown while this device is rung remotely");
        ring.setSound(null, null); // RingService plays the sound itself on the alarm stream
        ring.enableVibration(false); // RingService vibrates itself
        ring.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(ring);

        NotificationChannel lost = new NotificationChannel(CHANNEL_LOST, "Find My Device: lost mode", NotificationManager.IMPORTANCE_HIGH);
        lost.setDescription("Shown when this device has been marked as lost");
        lost.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(lost);

        NotificationChannel info = new NotificationChannel(CHANNEL_INFO, "Find My Device: location", NotificationManager.IMPORTANCE_LOW);
        info.setDescription("Shown when this device's location is shared through Find My Device");
        nm.createNotificationChannel(info);
    }

    static PendingIntent openAppIntent(Context context, int requestCode) {
        Intent intent = new Intent(context, MainActivity.class)
            .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra("fmd", true);
        return PendingIntent.getActivity(
            context,
            requestCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
    }

    static void showLostMode(Context context) {
        ensureChannels(context);
        Notification n = new NotificationCompat.Builder(context, CHANNEL_LOST)
            .setSmallIcon(R.drawable.ic_stat_fmd)
            .setContentTitle("This device is lost")
            .setContentText("This device is lost — open the app")
            .setStyle(new NotificationCompat.BigTextStyle().bigText("This device is lost — open the app"))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true) // Android 14+ lets the user swipe away most ongoing notifications anyway
            .setAutoCancel(false)
            .setContentIntent(openAppIntent(context, ID_LOST))
            .build();
        notify(context, ID_LOST, n);
    }

    static void clearLostMode(Context context) {
        cancel(context, ID_LOST);
    }

    /**
     * Brief, quiet notice after a location was shared. It keeps the user informed and also means the
     * high-priority FCM message led to user-visible content (FCM may deprioritise apps whose
     * high-priority messages never do).
     */
    static void showLocated(Context context) {
        ensureChannels(context);
        Notification n = new NotificationCompat.Builder(context, CHANNEL_INFO)
            .setSmallIcon(R.drawable.ic_stat_fmd)
            .setContentTitle("Location shared")
            .setContentText("This device's location was sent to your ForYou account (Find My Device).")
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setAutoCancel(true)
            .setTimeoutAfter(10 * 60 * 1000L)
            .setContentIntent(openAppIntent(context, ID_LOCATED))
            .build();
        notify(context, ID_LOCATED, n);
    }

    /** Notification used only when WorkManager runs the locate job as a foreground service (Android 11 and lower). */
    static Notification locatingNotification(Context context) {
        ensureChannels(context);
        return new NotificationCompat.Builder(context, CHANNEL_INFO)
            .setSmallIcon(R.drawable.ic_stat_fmd)
            .setContentTitle("Finding this device")
            .setContentText("Sharing this device's location with your ForYou account")
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .build();
    }

    static void notify(Context context, int id, Notification n) {
        // POST_NOTIFICATIONS (Android 13+) may be missing; then there's nothing we can show.
        if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return;
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(id, n);
    }

    static void cancel(Context context, int id) {
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.cancel(id);
    }
}
