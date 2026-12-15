# Find My Device — Android native side

Locate, ring, lost mode and app-data wipe for the ForYou Android app (Capacitor 8.6, `com.charansai.foryou`).
The web UI starts commands. The backend sends them as **high-priority, data-only FCM messages**, and native code
runs them even when the app is in the background or has been killed.

> **Not compiled yet.** This code was written on a machine without the Android SDK or a JDK. Before you rely on
> it, build it (`./gradlew assembleDebug`) and work through the [manual test checklist](#manual-test-checklist).
> See [Unverified](#unverified--check-on-first-build) for the parts most likely to need fixes.

## Files

| File | Role |
|---|---|
| `android/app/src/main/java/com/charansai/foryou/fmd/FmdMessagingService.java` | The app's only FCM service. It subclasses the push plugin's `MessagingService`. |
| `.../fmd/FmdCommands.java` | Checks and de-duplicates the command, then sends it to the right handler. |
| `.../fmd/LocateWorker.java` | `locate`: a WorkManager expedited job that gets a fused location plus battery state, uploads it and acks. |
| `.../fmd/RingService.java` | `ring` / `stop_ring`: a foreground service (`mediaPlayback`) that plays on the alarm stream and vibrates. |
| `.../fmd/FmdNotifications.java` | Notification channels (`fmd_ring`, `fmd_lost`, `fmd_info`), the lost-mode notification and the "location shared" notice. |
| `.../fmd/AppWiper.java` | `wipe`: clears WebView storage and cookies, then calls `ActivityManager.clearApplicationUserData()`. |
| `.../fmd/FmdApi.java` | HTTPS POST to `/api/v1/devices/self/...` with the WebView session cookie and a 10 s timeout. |
| `.../fmd/FmdConfig.java` | Reads `server.url` from `assets/capacitor.config.json`, validates UUIDs and remembers recent command ids. |
| `.../fmd/FindMyDevicePlugin.java` | Capacitor plugin `FindMyDevice`, registered in `MainActivity` before `super.onCreate`. |
| `android/app/src/main/res/drawable/ic_stat_fmd.xml` | Monochrome status-bar icon. |
| `src/features/devices/services/findMyDeviceNative.ts` | Typed JS wrappers. They do nothing and return `null` outside the Android app. |

The changes to existing files are in `AndroidManifest.xml` (permissions, services and the FCM service swap),
`app/build.gradle` (dependencies), `variables.gradle` (versions) and `MainActivity.java` (`registerPlugin`).

## Setup

1. **Server URL.** Native code reads `server.url` from the `capacitor.config.json` that `npx cap sync` copies into
   `app/src/main/assets`. Build with `CAP_SERVER_URL=https://<host> npx cap sync android`. If the URL is missing or
   is not `https://`, the code sends nothing: no location upload and no acks.
2. **Firebase.** `app/google-services.json` must be present, as it already is for push.
3. **Dependencies.** These are pinned in `variables.gradle`:
   - `com.google.android.gms:play-services-location:21.3.0`
   - `androidx.work:work-runtime:2.10.1`
   - `com.google.firebase:firebase-messaging:25.0.1`. The app module now declares this itself because the push plugin
     declares it as `implementation`, which keeps it off the app's compile classpath. The plugin reads the same
     `firebaseMessagingVersion` variable, so both use one version.
4. **Session cookie.** Native calls send `CookieManager.getCookie(serverUrl)`. The backend sets the cookie with
   `max_age`, which makes it a persistent cookie, so WebView keeps it across process restarts. The plugin also calls
   `CookieManager.flush()` whenever the app is paused. If the backend ever switches to a cookie with no expiry,
   background commands would stop working after the app is killed.

## How the FCM service is intercepted, and why this way

`@capacitor/push-notifications` 8.1.3 declares `com.capacitorjs.plugins.pushnotifications.MessagingService` in its
manifest with the `com.google.firebase.MESSAGING_EVENT` filter. Only one service should handle that action.

- In the app manifest, the plugin's service gets `tools:node="remove"` and `.fmd.FmdMessagingService` is declared in
  its place.
- `FmdMessagingService extends MessagingService`. The plugin's class is public and non-final, and
  `onMessageReceived` and `onNewToken` are public.
  - If `data.type == "fmd"`, the message goes to `FmdCommands` and the plugin never sees it.
  - Otherwise `super.onMessageReceived()` runs. That is the plugin's own code, which calls
    `PushNotificationsPlugin.sendRemoteMessage()`. Call and message notifications behave exactly as before.
  - `onNewToken` is inherited unchanged.
- Notification messages (with a `notification` payload) are still shown by the Firebase SDK itself while the app is
  in the background, as before. FMD messages are data-only, so `onMessageReceived` always runs for them.

## Behaviour

| Command | What happens | Ack |
|---|---|---|
| `locate` | Enqueues an expedited `LocateWorker`. The worker checks the location permission, checks that location is on, calls `getCurrentLocation(PRIORITY_HIGH_ACCURACY, 30 s, max age 60 s)`, falls back to `getLastLocation()`, reads `BatteryManager`, POSTs `/location` with `command_id`, then shows a quiet "Location shared" notification. On a network error it retries up to 2 times. | `completed`, or `failed` with one of: `location permission not granted`, `location off`, `no location fix (background location permission not granted)`, `upload failed (code)` |
| `ring` | `startForegroundService(RingService)`. Plays `res/raw/ringtone.wav` in a loop with `USAGE_ALARM` and the alarm stream at maximum volume, falling back to the default alarm and then the default ringtone. It vibrates (alarm usage), shows a high-priority notification with **Stop**, and uses a full-screen intent if allowed. It stops after `seconds` (default 30, maximum 120) and restores the alarm volume. | `completed` as soon as the service start is accepted, otherwise `failed` |
| `stop_ring` | Stops the ringing service if it's running. | `completed` |
| `lost_mode` | Shows an ongoing high-priority notification, "This device is lost — open the app", that opens the app. The web UI shows the lost screen. JS can remove the notification with `clearFmdLostModeNotification()`. | `completed` |
| `wipe` | `WebStorage.deleteAllData()`, `CookieManager.removeAllCookies()` and `flush()` on the main thread, cancels FMD jobs, then `ActivityManager.clearApplicationUserData()`. That call is the same as *Settings → Clear storage*: it erases every private file (including `app_webview` with IndexedDB keys, cookies, caches and shared prefs), revokes runtime permissions, clears notifications and kills the process. If it returns false, the fallback deletes `cache`, `code_cache` and `app_webview*`, then kills the process. | None. The session is revoked and the data is gone. |

Other rules:

- A 401 response, or no cookie at all, means the session is gone. The handler stops and does not send an ack.
- Messages whose `command_id` is not a UUID are ignored. The last 25 command ids are remembered so a duplicate FCM
  delivery is not executed twice.
- Logs never contain coordinates, cookies or request bodies. They contain only the command name, HTTP status codes
  and exception class names.
- The HTTP client does not follow redirects, so the cookie can only ever go to the configured origin. It sends no
  `Origin` header.

**Wipe erases this app's data, not the phone.** A factory reset needs a Device Admin (deprecated) or a Device Policy
Controller (`DevicePolicyManager.wipeData`). Google Play allows that only for enterprise or device-management apps,
so it is out of scope. Wipe does **not** uninstall the app or remove an Android Keystore entry the system keeps
elsewhere. ForYou keeps its keys in WebView IndexedDB, which is erased.

**Trust model.** Commands are trusted because they arrive through FCM, and only the holder of the Firebase service
account (the backend) can send them. Nothing on the device checks `device_id`. Protect the FCM credentials
accordingly.

## Why WorkManager expedited work for `locate`

- Firebase gives `onMessageReceived` roughly 10–20 s, depending on the Android version. A cold GPS fix can take up
  to 30 s, plus the upload. Firebase's own guidance for longer work after a high-priority message is a WorkManager
  **expedited** job.
- On **Android 12+**, expedited work is an expedited JobScheduler job. The app can schedule it from the background,
  and it runs right away. It is not deferred by Doze or App Standby while the app still has expedited quota. Without
  quota it falls back to normal work (`RUN_AS_NON_EXPEDITED_WORK_REQUEST`), and Doze can delay that.
- On **Android 11 and lower**, WorkManager runs expedited work in its own short foreground service.
  `getForegroundInfo()` supplies the "Finding this device" notification for it.
- **Why not a `location` foreground service?** On Android 11+, a foreground service started from the background
  gets no while-in-use location access. Android 14+ throws a `SecurityException` if you start a `location`-type
  foreground service from the background without background location access. Background location access is
  therefore what actually matters, and with it a plain job can read location.
- Without `ACCESS_BACKGROUND_LOCATION`, `locate` works only while the app is visible. Otherwise it acks `failed`
  with a reason that names the missing permission.

## Android version caveats

- **Doze and App Standby.** The backend must send FMD messages with `android.priority = "high"`. High priority
  wakes the device and temporarily allowlists the app, which gives it network access and lets it start foreground
  services. FCM can **deprioritise** high-priority messages from an app that doesn't show anything to the user, so
  every command produces a notification. `locate` shows a quiet "Location shared" notice.
- **Background location limits (Android 8+).** Apps in the background get only a few location updates per hour.
  `getCurrentLocation` may therefore return a cached fix (no older than 60 s) or wait longer. The last known
  location is the fallback. Battery Saver can turn off GPS when the screen is off (*location mode* setting).
  OEM battery managers (Xiaomi, Huawei, Samsung "sleeping apps") can block FCM delivery altogether.
- **Android 10 (API 29).** `ACCESS_BACKGROUND_LOCATION` exists from this version. The dialog offers "Allow all the
  time".
- **Android 11+ (API 30).** Background location must be requested **separately, after** foreground location. The
  system opens the app's settings page instead of showing a dialog. After two denials the request is auto-denied,
  so the UI should use `openFmdAppSettings()`.
- **Android 12+ (API 31).** Background foreground-service starts need an exemption. A high-priority FCM message
  counts as one, but only if FCM delivered it as high priority. If it was downgraded, `startForegroundService`
  throws `ForegroundServiceStartNotAllowedException` and `ring` acks `failed`. The user may grant only approximate
  location (`precise: false`).
- **Android 13+ (API 33).** `POST_NOTIFICATIONS` is a runtime permission. Without it, ringing still plays, but the
  Stop notification and the lost-mode notice are hidden.
- **Android 14+ (API 34).**
  - A foreground-service type and its permission are required (`mediaPlayback` +
    `FOREGROUND_SERVICE_MEDIA_PLAYBACK`).
  - `USE_FULL_SCREEN_INTENT` is granted by default only to calling and alarm apps. The code checks
    `canUseFullScreenIntent()` and otherwise shows a heads-up notification.
  - Users can swipe away "ongoing" notifications. Swiping the ring notification stops the ringing. The lost-mode
    notice can be dismissed.
- **Android 15 (API 35).** Foreground-service timeouts apply to `dataSync` and `mediaProcessing`, not to
  `mediaPlayback`. Ringing lasts at most 2 minutes anyway.
- **Do Not Disturb.** Alarms play in priority-only DND, which is the default. In "Total silence", the alarm stream is
  muted and an app can't override that without notification-policy access, which we don't request.

## Play Store requirements

- **Background location declaration** (Play Console → App content → Sensitive permissions → Location). You need:
  - a core-feature justification, for example "Find My Device: locate your lost phone from another device";
  - a short video showing the in-app prominent disclosure and the runtime prompt;
  - a **prominent in-app disclosure shown before the runtime prompt**. It must say that the app collects location
    data "even when the app is closed or not in use" to enable Find My Device, and what is shared with whom. The web
    UI must show this before it calls `requestFmdBackgroundPermission()`.
- **Foreground service types** (Play Console → App content → Foreground service permissions). Declare
  `mediaPlayback` for "ring a lost device remotely", with a video.
- **Full-screen intent.** On Android 14+, Play restricts `USE_FULL_SCREEN_INTENT` to calling and alarm apps.
  Either justify it as an alarm-like feature or remove the permission. The code works without it.
- **Data safety form.** Declare precise and approximate location (collected; purpose: app functionality), and device
  identifiers if the backend stores the model and manufacturer.
- Factory-reset style wipe (Device Admin) is **not** used, so there is no Device Admin policy review.

## JS usage (web UI)

```ts
import {
  findMyDeviceAvailable, getFmdPermissionStatus, requestFmdForegroundPermission,
  requestFmdBackgroundPermission, openFmdAppSettings, getFmdDeviceInfo, stopFmdRinging,
} from './services/findMyDeviceNative';

if (findMyDeviceAvailable()) {
  let s = await getFmdPermissionStatus();
  if (s?.foreground !== 'granted') s = await requestFmdForegroundPermission();
  if (s?.foreground === 'granted' && s.background !== 'granted') {
    // Show the prominent background-location disclosure first (Play policy), then:
    s = await requestFmdBackgroundPermission(); // Android 11+: opens Settings; pick "Allow all the time"
    if (s?.background !== 'granted') { /* offer openFmdAppSettings() */ }
  }
}
```

The plugin also has `requestNotificationPermission`, `isRinging` and `clearLostModeNotification`.
`getDeviceInfo()` returns `{manufacturer, model, osVersion, appVersion}`. iOS is not implemented, so every wrapper
returns `null` or does nothing there.

## Unverified — check on first build

None of the following has been compiled or run.

- **Java compile.** Watch for API signatures, especially these:
  - WorkManager 2.10: `Worker#getForegroundInfo()` override, `setExpedited(OutOfQuotaPolicy)`,
    `ForegroundInfo(int, Notification)`.
  - Play services location 21.3.0: `CurrentLocationRequest.Builder#setDurationMillis` and
    `#setMaxUpdateAgeMillis`, `Priority.PRIORITY_HIGH_ACCURACY`.
  - `Service#startForeground(int, Notification, int)`.
  - `VibrationAttributes.createForUsage`.
  - `NotificationManager#canUseFullScreenIntent`.
- **Dependencies.**
  - Whether the pinned versions resolve and work with AGP 8.13 / compileSdk 36. Newer versions may exist; bump them
    if Gradle suggests it.
  - Whether `work-runtime` (Kotlin) pulls in kotlin-stdlib without duplicate-class conflicts.
- **Manifest merge.**
  - Whether `tools:node="remove"` removes the plugin's service. Check
    `app/build/intermediates/merged_manifests/.../AndroidManifest.xml`: it must contain exactly one
    `MESSAGING_EVENT` service, `.fmd.FmdMessagingService`.
  - Lint (`MissingPermission`, `ObsoleteSdkInt`, etc.).
- **Runtime behaviour not exercised on a device.**
  - Is `CookieManager.getCookie()` safe on FCM's worker thread in a process where no WebView has been created?
    It is expected to work: Chromium supports background-thread `getCookie`.
  - Does `WebStorage.deleteAllData()` work in a process with no Activity?
  - Does `clearApplicationUserData()` return true from a background FCM context?
  - Do expedited jobs really get network access in Doze?
  - Does `startForegroundService` from `onMessageReceived` succeed on Android 12–15 when the message arrives
    deprioritised?
  - Does the alarm stream play at full volume on OEM ROMs in silent mode?
  - Does Capacitor's `requestPermissionForAlias` with only `ACCESS_BACKGROUND_LOCATION` open the settings page on
    Android 11+ and resolve when the user returns?
- **Not implemented.**
  - Stopping the ringing from the lock screen without notification permission (Android 13+ with notifications
    denied).
  - Ending lost mode from the server. There is no `end_lost_mode` command, so the web UI should call
    `clearFmdLostModeNotification()`.
  - iOS.

## Manual test checklist

Use a physical device for each, and repeat the key cases on Android 10, 12 and 14/15.

1. Build, install and sign in. Grant notification permission. In the web UI, grant foreground and then background
   location ("Allow all the time").
2. **Existing push is unchanged.** With the app in the foreground, background and swiped away: an incoming call
   still rings on the Calls channel, messages notify, and the `registration` token event still fires on a fresh
   install.
3. **Locate, foreground.** The server receives a location with the `command_id`, then ack `completed`. A
   "Location shared" notification appears.
4. **Locate, background.** Swipe the app from recents, wait 1 minute, send `locate`. The location arrives within
   about 35 s.
5. **Locate in Doze.** Run `adb shell dumpsys deviceidle force-idle`, send a high-priority `locate`. It is still
   delivered. Run `adb shell dumpsys deviceidle unforce` afterwards.
6. **Locate without background permission.** Choose "Allow only while using the app", close the app, send `locate`.
   The ack is `failed` with a message mentioning background location.
7. **Locate with location turned off** in Quick Settings: ack `failed`, "location off". **Locate with the
   permission denied**: ack `failed`, "location permission not granted".
8. **Ring.** With the phone on silent or vibrate and the app killed, send `ring` with `seconds=10`. The phone plays
   loudly with vibration, and the notification has Stop. It stops after 10 s and the alarm volume is restored. The
   ack is `completed`.
9. **Ring then stop.** Send `ring`, then press Stop in the notification. Repeat with `stop_ring` from the server,
   and again with `stopFmdRinging()` from JS. Swiping the notification away (Android 14+) also stops it.
10. **Ring on a locked screen.** The full-screen intent shows if it is allowed. Otherwise a heads-up notification
    appears.
11. **Ring limits.** `seconds` of 0, absent, `abc` or 999 rings for 30 s, 30 s, 30 s and 120 s.
12. **Lost mode.** Send `lost_mode`. The ongoing notification appears, tapping it opens the app, and
    `clearFmdLostModeNotification()` removes it.
13. **Wipe.** With the app killed, send `wipe`. Open the app: it is signed out, IndexedDB is empty (no keys), and
    location and notification permissions are revoked. No ack is received. Repeat with the app open in the
    foreground: the app closes immediately.
14. **Signed out.** Sign out, then send `locate`. No upload and no ack (treated as 401).
15. **Duplicate delivery.** Send the same `command_id` twice. It runs once.
16. **Non-https build.** Without `server.url`, or with a non-https one, nothing is sent and the app does not crash.
17. **Logs.** Run `adb logcat | grep -i FindMyDevice`. It shows no coordinates and no cookie.
