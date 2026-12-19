import { effect, Injectable, signal } from '@angular/core';
import { Capacitor, registerPlugin } from '@capacitor/core';

export type Theme = 'light' | 'dark';

interface SystemBarsPlugin {
  setSystemBars(options: { bgColor: string; dark: boolean }): Promise<void>;
}

const SystemBarsBridge = registerPlugin<SystemBarsPlugin>('Down4MoreBridge');

@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly KEY = 'd4m-theme';
  readonly theme = signal<Theme>(this.initial());

  constructor() {
    effect(() => {
      const t = this.theme();
      document.documentElement.dataset['theme'] = t;
      try {
        localStorage.setItem(this.KEY, t);
      } catch {
        /* private mode: ignore */
      }
      if (Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android') {
        void SystemBarsBridge.setSystemBars({
          bgColor: t === 'dark' ? '#111418' : '#FDF0F0',
          dark: t === 'dark',
        }).catch(() => undefined);
      }
    });
  }

  toggle(): void {
    this.theme.update((t) => (t === 'dark' ? 'light' : 'dark'));
  }

  private initial(): Theme {
    try {
      const s = localStorage.getItem(this.KEY);
      if (s === 'light' || s === 'dark') return s;
    } catch {
      /* ignore */
    }
    return typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: dark)').matches
      ? 'dark'
      : 'light';
  }
}
