package com.charansai.foryou.fmd;

import android.util.Log;
import androidx.annotation.NonNull;
import com.capacitorjs.plugins.pushnotifications.MessagingService;
import com.google.firebase.messaging.RemoteMessage;
import java.util.Map;

/**
 * The app's single FCM service. It replaces the push-notifications plugin's MessagingService in the
 * manifest (only one service may handle com.google.firebase.MESSAGING_EVENT) and extends it, so every
 * non-"fmd" message and token refresh goes through exactly the plugin code as before.
 */
public class FmdMessagingService extends MessagingService {

    @Override
    public void onMessageReceived(@NonNull RemoteMessage remoteMessage) {
        Map<String, String> data = remoteMessage.getData();
        if (data == null || !"fmd".equals(data.get("type"))) {
            super.onMessageReceived(remoteMessage);
            return;
        }
        try {
            FmdCommands.handle(getApplicationContext(), data);
        } catch (Throwable t) {
            Log.w(FmdConfig.TAG, "fmd command crashed: " + t.getClass().getSimpleName());
        }
    }

    // onNewToken(...) is inherited from the plugin's MessagingService unchanged.
}
