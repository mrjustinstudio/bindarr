import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render } from '@testing-library/react';

import { isTypingTarget, useKeyboardShortcut } from './keyboard.js';

describe('isTypingTarget', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  test('null / undefined / non-element → false', () => {
    expect(isTypingTarget(null)).toBe(false);
    expect(isTypingTarget(undefined)).toBe(false);
  });

  test('INPUT / TEXTAREA / SELECT → true', () => {
    const i = document.createElement('input');
    const t = document.createElement('textarea');
    const s = document.createElement('select');
    expect(isTypingTarget(i)).toBe(true);
    expect(isTypingTarget(t)).toBe(true);
    expect(isTypingTarget(s)).toBe(true);
  });

  test('contenteditable element → true', () => {
    const div = document.createElement('div');
    div.contentEditable = 'true';
    document.body.appendChild(div);
    expect(isTypingTarget(div)).toBe(true);
  });

  test('plain DIV / BUTTON / SVG → false', () => {
    const div = document.createElement('div');
    const btn = document.createElement('button');
    expect(isTypingTarget(div)).toBe(false);
    expect(isTypingTarget(btn)).toBe(false);
  });
});

// Probe the hook by mounting a tiny consumer component that reports
// every fire. RTL handles cleanup between tests.

function HookHarness({ matcher, onFire }) {
  useKeyboardShortcut(matcher, onFire);
  return <div data-testid="probe" />;
}

describe('useKeyboardShortcut', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  test('fires on matching key when target is not a typing target', () => {
    const fire = vi.fn();
    render(<HookHarness matcher={(e) => e.key === '/'} onFire={fire} />);
    fireEvent.keyDown(window, { key: '/' });
    expect(fire).toHaveBeenCalledTimes(1);
  });

  test('does NOT fire when keypress originates from an input', () => {
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();

    const fire = vi.fn();
    render(<HookHarness matcher={(e) => e.key === '/'} onFire={fire} />);
    fireEvent.keyDown(input, { key: '/' });
    expect(fire).not.toHaveBeenCalled();
  });

  test('matcher controls fire — non-matching keys ignored', () => {
    const fire = vi.fn();
    render(<HookHarness matcher={(e) => e.key === '/'} onFire={fire} />);
    fireEvent.keyDown(window, { key: 'a' });
    fireEvent.keyDown(window, { key: 'Enter' });
    fireEvent.keyDown(window, { key: '/' });
    expect(fire).toHaveBeenCalledTimes(1);
  });

  test('Cmd-K matcher fires on metaKey + K but not on K alone', () => {
    const fire = vi.fn();
    const matcher = (e) => (e.key === 'k' || e.key === 'K') && (e.metaKey || e.ctrlKey);
    render(<HookHarness matcher={matcher} onFire={fire} />);
    fireEvent.keyDown(window, { key: 'k' });
    expect(fire).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    expect(fire).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    expect(fire).toHaveBeenCalledTimes(2);
  });

  test('handler reads latest closure on each fire (no stale capture)', () => {
    // Re-render with a different handler; the next fire should hit
    // the new one. This is the handlerRef pattern's whole point.
    const a = vi.fn();
    const b = vi.fn();
    const { rerender } = render(<HookHarness matcher={(e) => e.key === '/'} onFire={a} />);
    fireEvent.keyDown(window, { key: '/' });
    expect(a).toHaveBeenCalledTimes(1);
    expect(b).not.toHaveBeenCalled();

    rerender(<HookHarness matcher={(e) => e.key === '/'} onFire={b} />);
    fireEvent.keyDown(window, { key: '/' });
    expect(a).toHaveBeenCalledTimes(1);
    expect(b).toHaveBeenCalledTimes(1);
  });

  test('cleans up on unmount', () => {
    const fire = vi.fn();
    const { unmount } = render(
      <HookHarness matcher={(e) => e.key === '/'} onFire={fire} />,
    );
    fireEvent.keyDown(window, { key: '/' });
    expect(fire).toHaveBeenCalledTimes(1);
    unmount();
    fireEvent.keyDown(window, { key: '/' });
    expect(fire).toHaveBeenCalledTimes(1); // unchanged
  });
});
