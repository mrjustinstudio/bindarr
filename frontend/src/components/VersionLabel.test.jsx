import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('../api.js', () => ({ getJSON: vi.fn(() => Promise.resolve({ version: '9.8.7' })) }));
import VersionLabel from './VersionLabel.jsx';

describe('VersionLabel', () => {
  it('shows the version the server reports', async () => {
    render(<VersionLabel />);
    expect(await screen.findByText('Bindarr 9.8.7')).toBeTruthy();
  });
});
