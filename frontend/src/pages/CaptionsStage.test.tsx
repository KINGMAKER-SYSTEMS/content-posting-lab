import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { CaptionsStagePage } from './CaptionsStage';
import { useWorkflowStore } from '../stores/workflowStore';

vi.mock('./Captions', () => ({
  CaptionsPage: () => <div data-testid="scrape-page">scrape page</div>,
}));

vi.mock('./Burn', () => ({
  BurnPage: () => <div data-testid="burn-page">burn page</div>,
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <CaptionsStagePage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

function wrapperDisplay(testId: string) {
  return (screen.getByTestId(testId).parentElement as HTMLElement).style.display;
}

beforeEach(() => {
  useWorkflowStore.setState({ captionJobActive: false, burnReadyCount: 0 });
});

afterEach(() => {
  cleanup();
});

describe('CaptionsStagePage', () => {
  it('switches between the Scrape and Burn sub-tabs, mounting Burn lazily and keeping Scrape mounted', () => {
    renderAt('/captions');

    expect(screen.getByTestId('location').textContent).toBe('/captions');
    expect(wrapperDisplay('scrape-page')).toBe('block');
    expect(screen.queryByTestId('burn-page')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /^Burn/ }));

    expect(screen.getByTestId('location').textContent).toBe('/captions/burn');
    expect(wrapperDisplay('burn-page')).toBe('block');
    expect(wrapperDisplay('scrape-page')).toBe('none');

    fireEvent.click(screen.getByRole('button', { name: /^Scrape/ }));

    expect(screen.getByTestId('location').textContent).toBe('/captions');
    expect(wrapperDisplay('scrape-page')).toBe('block');
    expect(wrapperDisplay('burn-page')).toBe('none');
  });

  it('opens directly on /captions/burn without mounting Scrape until visited', () => {
    renderAt('/captions/burn');

    expect(wrapperDisplay('burn-page')).toBe('block');
    expect(screen.queryByTestId('scrape-page')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /^Scrape/ }));

    expect(screen.getByTestId('location').textContent).toBe('/captions');
    expect(wrapperDisplay('scrape-page')).toBe('block');
    expect(wrapperDisplay('burn-page')).toBe('none');
  });

  it('shows the LIVE badge on Scrape and the ready count on Burn', () => {
    useWorkflowStore.setState({ captionJobActive: true, burnReadyCount: 3 });
    renderAt('/captions');

    expect(screen.getByRole('button', { name: /^Scrape/ }).textContent).toContain('LIVE');
    expect(screen.getByRole('button', { name: /^Burn/ }).textContent).toContain('3');
  });
});
