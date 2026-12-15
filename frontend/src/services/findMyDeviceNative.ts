/**
 * Find My Device — bindings for the Android native plugin `FindMyDevice`
 * (android/app/src/main/java/com/charansai/foryou/fmd/FindMyDevicePlugin.java).
 *
 * Every wrapper is a no-op that returns null in a normal browser, and on platforms where the plugin
 * isn't implemented (iOS for now). Commands (locate / ring / lost mode / wipe) arrive by FCM and are
 * handled natively even when the app is closed; this file only covers permissions and controls.
 */

import { Capacitor, registerPlugin } from '@capacitor/core';

export type FmdPermission = 'granted' | 'denied' | 'prompt';

export interface FmdPermissionStatus {
  /** Location while the app is open (precise or approximate). */
  foreground: FmdPermission;
  /** Location while the app is closed ("Allow all the time"). Needed for remote locate. */
  background: FmdPermission;
  /** Notifications (ringing / lost-mode notices). */
  notifications: FmdPermission;
  /** True when precise (fine) location is granted, false for approximate only. */
  precise: boolean;
}

export interface FmdDeviceInfo {
  manufacturer: string;
  model: string;
  osVersion: string;
  appVersion: string | null;
}

interface FindMyDevicePlugin {
  getPermissionStatus(): Promise<FmdPermissionStatus>;
  requestForegroundPermission(): Promise<FmdPermissionStatus>;
  requestBackgroundPermission(): Promise<FmdPermissionStatus>;
  requestNotificationPermission(): Promise<FmdPermissionStatus>;
  openAppSettings(): Promise<void>;
  getDeviceInfo(): Promise<FmdDeviceInfo>;
  stopRinging(): Promise<void>;
  isRinging(): Promise<{ ringing: boolean }>;
  clearLostModeNotification(): Promise<void>;
}

const FindMyDevice = registerPlugin<FindMyDevicePlugin>('FindMyDevice');

/** True only inside the native app on a platform that ships the plugin (Android). */
export const findMyDeviceAvailable = (): boolean =>
  Capacitor.isNativePlatform() && Capacitor.isPluginAvailable('FindMyDevice');

export async function getFmdPermissionStatus(): Promise<FmdPermissionStatus | null> {
  if (!findMyDeviceAvailable()) return null;
  return FindMyDevice.getPermissionStatus();
}

/** Shows the system location dialog (the user may choose "approximate" or "only this time"). */
export async function requestFmdForegroundPermission(): Promise<FmdPermissionStatus | null> {
  if (!findMyDeviceAvailable()) return null;
  return FindMyDevice.requestForegroundPermission();
}

/**
 * Asks for "Allow all the time". Call only after foreground location is granted (rejects with code
 * FOREGROUND_REQUIRED otherwise). On Android 11+ this opens the app's location settings page instead
 * of a dialog — tell the user to pick "Allow all the time" there; the promise resolves when they
 * come back. If it resolves still 'denied', offer openFmdAppSettings().
 */
export async function requestFmdBackgroundPermission(): Promise<FmdPermissionStatus | null> {
  if (!findMyDeviceAvailable()) return null;
  return FindMyDevice.requestBackgroundPermission();
}

export async function requestFmdNotificationPermission(): Promise<FmdPermissionStatus | null> {
  if (!findMyDeviceAvailable()) return null;
  return FindMyDevice.requestNotificationPermission();
}

/** Opens the system settings page for this app (for permissions the user has permanently denied). */
export async function openFmdAppSettings(): Promise<void> {
  if (!findMyDeviceAvailable()) return;
  await FindMyDevice.openAppSettings();
}

export async function getFmdDeviceInfo(): Promise<FmdDeviceInfo | null> {
  if (!findMyDeviceAvailable()) return null;
  return FindMyDevice.getDeviceInfo();
}

/** Stops a remote "ring" that is playing on this device. */
export async function stopFmdRinging(): Promise<void> {
  if (!findMyDeviceAvailable()) return;
  await FindMyDevice.stopRinging();
}

export async function isFmdRinging(): Promise<boolean | null> {
  if (!findMyDeviceAvailable()) return null;
  return (await FindMyDevice.isRinging()).ringing;
}

/** Removes the "This device is lost" notification (e.g. after the owner signs in and ends lost mode). */
export async function clearFmdLostModeNotification(): Promise<void> {
  if (!findMyDeviceAvailable()) return;
  await FindMyDevice.clearLostModeNotification();
}
