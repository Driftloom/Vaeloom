import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ThemeProvider, useTheme } from '../useTheme';

function Probe() {
  const { theme, toggleTheme, setTheme } = useTheme();
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <button type="button" onClick={toggleTheme}>
        Toggle
      </button>
      <button type="button" onClick={() => setTheme('high-contrast')}>
        HC
      </button>
    </div>
  );
}

describe('ThemeProvider (SP-00)', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.className = '';
    document.documentElement.removeAttribute('data-theme');
    let meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    if (!meta) {
      meta = document.createElement('meta');
      meta.setAttribute('name', 'theme-color');
      document.head.appendChild(meta);
    }
    meta.setAttribute('content', '#000000');

    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: jest.fn().mockImplementation(() => ({
        matches: false,
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
      })),
    });
  });

  it('preserves persisted light theme and syncs theme-color to #FAFAFA on mount', async () => {
    localStorage.setItem('theme', 'light');
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );

    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute('data-theme', 'light');
    });
    expect(document.documentElement.classList.contains('light')).toBe(true);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute('content')).toBe(
      '#FAFAFA',
    );
  });

  it('syncs dark default theme-color to Calm Carbon #0D0D10', async () => {
    localStorage.setItem('theme', 'dark');
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );

    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    });
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute('content')).toBe(
      '#0D0D10',
    );
  });

  it('updates html class, data-theme, and theme-color across toggleTheme and setTheme', async () => {
    localStorage.setItem('theme', 'dark');
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Toggle' }));
    expect(document.documentElement.classList.contains('theme-switching')).toBe(true);
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute('data-theme', 'light');
    });
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute('content')).toBe(
      '#FAFAFA',
    );
    await waitFor(() => {
      expect(document.documentElement.classList.contains('theme-switching')).toBe(false);
    });

    fireEvent.click(screen.getByRole('button', { name: 'HC' }));
    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute('data-theme', 'high-contrast');
    });
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute('content')).toBe(
      '#000000',
    );
  });
});
