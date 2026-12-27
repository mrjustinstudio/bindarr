// Global test setup. Loaded by Vitest before any test file runs
// (configured via `setupFiles` in vite.config.js).
//
// Pulls in @testing-library/jest-dom matchers (`toBeInTheDocument`,
// `toHaveTextContent`, etc.) and registers an RTL cleanup after each
// test so DOM nodes don't leak between cases.

import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';
import { cleanup } from '@testing-library/react';

afterEach(() => {
  cleanup();
});
