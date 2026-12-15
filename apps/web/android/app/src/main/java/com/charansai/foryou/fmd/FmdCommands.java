package com.charansai.foryou.fmd;

import android.content.Context;
import android.util.Log;
import java.util.Map;

/** Dispatches an FCM "fmd" data message. Runs on FCM's background thread inside onMessageReceived. */
final class FmdCommands {

    private FmdCommands() {}

    static void handle(Context context, Map<String, String> data) {
        Context app = context.getApplicationContext();
        String command = data.get("command");
        String commandId = data.get("command_id");
        if (!FmdConfig.isUuid(commandId)) {
            Log.w(FmdConfig.TAG, "ignoring fmd message without a valid command_id");
            return;
        }
        if (!FmdConfig.markCommandSeen(app, commandId)) {
            Log.i(FmdConfig.TAG, "duplicate fmd command ignored");
            return;
        }
        Log.i(FmdConfig.TAG, "fmd command: " + command);
        if (command == null) command = "";

        switch (command) {
            case "locate":
                try {
                    LocateWorker.enqueue(app, commandId);
                } catch (RuntimeException e) {
                    FmdApi.ack(app, commandId, false, "could not schedule location job");
                }
                break;
            case "ring":
                try {
                    RingService.start(app, RingService.clampSeconds(data.get("seconds")));
                    FmdApi.ack(app, commandId, true, "ringing");
                } catch (RuntimeException e) {
                    // e.g. ForegroundServiceStartNotAllowedException if the message wasn't high priority
                    Log.w(FmdConfig.TAG, "ring start failed: " + e.getClass().getSimpleName());
                    FmdApi.ack(app, commandId, false, "could not start ringing: " + e.getClass().getSimpleName());
                }
                break;
            case "stop_ring":
                RingService.stop(app);
                FmdApi.ack(app, commandId, true, "stopped");
                break;
            case "lost_mode":
                FmdNotifications.showLostMode(app);
                FmdApi.ack(app, commandId, true, "lost mode notification shown");
                break;
            case "wipe":
                // No ack: the server revokes the session, and afterwards there's no cookie anyway.
                AppWiper.wipe(app);
                break;
            default:
                FmdApi.ack(app, commandId, false, "unknown command");
                break;
        }
    }
}
