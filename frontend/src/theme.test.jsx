import { describe, expect, it, beforeEach, vi } from 'vitest';
import { act, render, screen, fireEvent } from '@testing-library/react';
import { MODE_KEY, resolve, setThemeMode } from './theme.js';
import { Appearance, SettingsContextForTests } from './pages/Settings.jsx';

let systemDark = false;
const mqListeners = new Set();

beforeEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove('dark');
  systemDark = false;
  mqListeners.clear();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return systemDark;
    },
    addEventListener: (_e, fn) => mqListeners.add(fn),
    removeEventListener: (_e, fn) => mqListeners.delete(fn),
  }));
});

describe('theme', () => {
  it('follows the system unless Light or Dark is chosen', () => {
    expect(resolve('system', true)).toBe('dark');
    expect(resolve('system', false)).toBe('light');
    expect(resolve('light', true)).toBe('light');
    expect(resolve('dark', false)).toBe('dark');
  });

  it('saves a choice and clears it again for System', () => {
    setThemeMode('dark');
    expect(localStorage.getItem(MODE_KEY)).toBe('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    setThemeMode('light');
    expect(document.documentElement.classList.contains('dark')).toBe(false);

    systemDark = true;
    setThemeMode('system');
    expect(localStorage.getItem(MODE_KEY)).toBeNull();
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });

  it('Settings offers System, Light and Dark and System tracks the device', () => {
    render(<Appearance />, { wrapper: SettingsStub });
    const system = screen.getByRole('radio', { name: /System/ });
    expect(system).toBeChecked();

    fireEvent.click(screen.getByRole('radio', { name: 'Dark' }));
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(screen.getByRole('radio', { name: 'Dark' })).toBeChecked();

    fireEvent.click(system);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    act(() => {
      systemDark = true;
      mqListeners.forEach((fn) => fn());
    });
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });
});

// Appearance sits in a Settings Section, which reads the Settings context.
function SettingsStub({ children }) {
  return (
    <SettingsContextForTests.Provider value={{ showAdvanced: false }}>{children}</SettingsContextForTests.Provider>
  );
}
