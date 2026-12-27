import { afterEach, beforeEach, describe, expect, test } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import ShortcutsModal from './ShortcutsModal.jsx';

// The modal listens at the window level for `?` and Esc. We render
// outside any router because nothing here uses routing — the
// component is a pure overlay.

describe('ShortcutsModal', () => {
  beforeEach(() => {
    // Each test starts with a fresh DOM.
    document.body.innerHTML = '';
  });

  afterEach(() => {
    // Clean up any focus traps RTL leaves around between cases.
    document.body.innerHTML = '';
  });

  test('does not render anything until ? is pressed', () => {
    render(<ShortcutsModal />);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('opens on ? when focus is not in a typing target', () => {
    render(<ShortcutsModal />);
    fireEvent.keyDown(window, { key: '?' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('Keyboard shortcuts')).toBeInTheDocument();
  });

  test('does NOT open when ? is pressed inside a text input', () => {
    // Setting up a focused input first so the keydown's target.tagName
    // is INPUT — the gate that prevents shortcut hijacking while typing.
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();

    render(<ShortcutsModal />);
    fireEvent.keyDown(input, { key: '?' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('does NOT open when ? is pressed inside a textarea', () => {
    const ta = document.createElement('textarea');
    document.body.appendChild(ta);
    ta.focus();

    render(<ShortcutsModal />);
    fireEvent.keyDown(ta, { key: '?' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('Esc closes the modal once open', () => {
    render(<ShortcutsModal />);
    fireEvent.keyDown(window, { key: '?' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('clicking the backdrop closes', () => {
    render(<ShortcutsModal />);
    fireEvent.keyDown(window, { key: '?' });
    const dialog = screen.getByRole('dialog');
    fireEvent.click(dialog);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  test('clicks inside the panel do not close', () => {
    render(<ShortcutsModal />);
    fireEvent.keyDown(window, { key: '?' });
    // The shortcut keys list lives in a <ul>. Clicking it shouldn't
    // bubble to the backdrop click handler.
    fireEvent.click(screen.getByText('Open this help'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  test('lists at least the ? and Esc shortcuts', () => {
    render(<ShortcutsModal />);
    fireEvent.keyDown(window, { key: '?' });
    expect(screen.getByText('Open this help')).toBeInTheDocument();
    expect(screen.getByText('Close drawer / modal / dropdown')).toBeInTheDocument();
  });
});
