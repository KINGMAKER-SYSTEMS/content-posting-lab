import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SlideshowPage } from './Slideshow';
import { useWorkflowStore } from '../stores/workflowStore';

const videoPaths = ['provider/prompt-one/clip.mp4', 'provider/prompt-two/clip.mp4'];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('Slideshow Block 2 video picker', () => {
  it.each(videoPaths)('submits the exact nested path %s', async (selectedPath) => {
    useWorkflowStore.setState({ activeProjectName: 'project' });
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let data: unknown = {};
      if (url.includes('/slideshow/project-videos')) {
        data = { videos: videoPaths.map((path) => ({ name: 'clip.mp4', path, full_path: `videos/${path}` })) };
      } else if (url.includes('/slideshow/images')) {
        data = { images: [{ name: 'photo.jpg' }] };
      } else if (url.includes('/slideshow/render-v2')) {
        // Stop before polling; this test exercises the submitted request.
        return { ok: false, status: 503 } as Response;
      }
      return { ok: true, json: async () => data } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
    await screen.findAllByAltText('photo.jpg');
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: 'Video' }));
    await screen.findByRole('option', { name: selectedPath });

    for (const path of videoPaths) {
      const option = screen.getByRole('option', { name: path }) as HTMLOptionElement;
      expect(option.value).toBe(path);
    }
    fireEvent.change(screen.getByRole('combobox', { name: 'Block 2 video' }), { target: { value: selectedPath } });
    fireEvent.click(screen.getByRole('button', { name: 'Render Slideshow' }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url]) => String(url).includes('/slideshow/render-v2'));
      expect(call).toBeDefined();
    });
    const call = vi.mocked(globalThis.fetch).mock.calls.find(([url]) => String(url).includes('/slideshow/render-v2'))!;
    const body = JSON.parse(String(call[1]?.body));
    expect(body.block2).toEqual({ source: selectedPath, source_type: 'video', duration: 3 });
  });
});
