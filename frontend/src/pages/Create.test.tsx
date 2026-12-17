import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { CreatePage } from './Create';
import { useWorkflowStore } from '../stores/workflowStore';

vi.mock('./Generate', () => ({
  GeneratePage: () => <div data-testid="generate-page">generate page</div>,
}));

vi.mock('./Clipper', () => ({
  ClipperPage: () => <div data-testid="clipper-page">clipper page</div>,
}));

vi.mock('./Recreate', () => ({
  RecreatePage: () => <div data-testid="recreate-page">recreate page</div>,
}));

vi.mock('./Slideshow', () => ({
  SlideshowPage: () => <div data-testid="slideshow-page">slideshow page</div>,
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <CreatePage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

function wrapperDisplay(testId: string) {
  return (screen.getByTestId(testId).parentElement as HTMLElement).style.display;
}

beforeEach(() => {
  useWorkflowStore.setState({ videoRunningCount: 0, recreateJobActive: false });
});

afterEach(() => {
  cleanup();
});

describe('CreatePage', () => {
  it('mounts sub-tabs lazily and keeps visited tabs mounted with display none', () => {
    renderAt('/create');

    expect(screen.getByTestId('location').textContent).toBe('/create');
    expect(wrapperDisplay('generate-page')).toBe('block');
    expect(screen.queryByTestId('clipper-page')).toBeNull();
    expect(screen.queryByTestId('recreate-page')).toBeNull();
    expect(screen.queryByTestId('slideshow-page')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /^Clipper/ }));

    expect(screen.getByTestId('location').textContent).toBe('/create/clipper');
    expect(wrapperDisplay('clipper-page')).toBe('block');
    expect(wrapperDisplay('generate-page')).toBe('none');
    expect(screen.queryByTestId('recreate-page')).toBeNull();
    expect(screen.queryByTestId('slideshow-page')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /^Recreate/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Slideshow/ }));

    expect(screen.getByTestId('location').textContent).toBe('/create/slideshow');
    expect(wrapperDisplay('slideshow-page')).toBe('block');
    expect(wrapperDisplay('recreate-page')).toBe('none');
    expect(wrapperDisplay('clipper-page')).toBe('none');
    expect(wrapperDisplay('generate-page')).toBe('none');

    // The Generate instance first mounted at /create is the same one shown again,
    // so in-progress generation state survives the round trip.
    const generatePage = screen.getByTestId('generate-page');
    fireEvent.click(screen.getByRole('button', { name: /^Generate/ }));

    expect(screen.getByTestId('location').textContent).toBe('/create');
    expect(screen.getByTestId('generate-page')).toBe(generatePage);
    expect(wrapperDisplay('generate-page')).toBe('block');
    expect(wrapperDisplay('clipper-page')).toBe('none');
    expect(wrapperDisplay('recreate-page')).toBe('none');
    expect(wrapperDisplay('slideshow-page')).toBe('none');
  });

  it('opens directly on /create/clipper without mounting Generate until visited', () => {
    renderAt('/create/clipper');

    expect(wrapperDisplay('clipper-page')).toBe('block');
    expect(screen.queryByTestId('generate-page')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /^Generate/ }));

    expect(screen.getByTestId('location').textContent).toBe('/create');
    expect(wrapperDisplay('generate-page')).toBe('block');
    expect(wrapperDisplay('clipper-page')).toBe('none');
  });

  it('shows the running count on Generate and LIVE on Recreate only while active', () => {
    renderAt('/create');

    expect(screen.getByRole('button', { name: /^Generate/ }).textContent).not.toContain('LIVE');
    expect(screen.getByRole('button', { name: /^Recreate/ }).textContent).not.toContain('LIVE');

    act(() => {
      useWorkflowStore.setState({ videoRunningCount: 2, recreateJobActive: true });
    });

    const generate = screen.getByRole('button', { name: /^Generate/ });
    const recreate = screen.getByRole('button', { name: /^Recreate/ });
    expect(generate.textContent).toContain('2');
    expect(recreate.textContent).toContain('LIVE');

    // LIVE is a success badge; the running count on the active tab uses the default variant.
    expect(generate.querySelector('[data-slot="badge"]')?.getAttribute('data-variant')).toBe('default');
    expect(recreate.querySelector('[data-slot="badge"]')?.getAttribute('data-variant')).toBe('success');
  });

  it('hides the badges once the jobs finish', () => {
    useWorkflowStore.setState({ videoRunningCount: 2, recreateJobActive: true });
    renderAt('/create');

    act(() => {
      useWorkflowStore.setState({ videoRunningCount: 0, recreateJobActive: false });
    });

    expect(screen.getByRole('button', { name: /^Generate/ }).textContent).not.toContain('2');
    expect(screen.getByRole('button', { name: /^Recreate/ }).textContent).not.toContain('LIVE');
  });
});
