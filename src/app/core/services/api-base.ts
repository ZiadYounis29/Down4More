import { Capacitor } from '@capacitor/core';
import { environment } from '../../../environments/environment';

/** Return the API base URL for web/Electron (/api) or native Capacitor (127.0.0.1:8000/api). */
export function resolveApiBaseUrl(): string {
  if (Capacitor.isNativePlatform()) {
    return 'http://127.0.0.1:8000/api';
  }
  return environment.apiBaseUrl;
}
