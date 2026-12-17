import { afterEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { SlideshowPage } from "./Slideshow";
import { useWorkflowStore } from "../stores/workflowStore";

const videoPaths = [
  "provider/prompt-one/clip.mp4",
  "provider/prompt-two/clip.mp4",
];

const realAddNotification = useWorkflowStore.getState().addNotification;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  useWorkflowStore.setState({ addNotification: realAddNotification });
});

describe("Slideshow Block 2 video picker", () => {
  it.each(videoPaths)(
    "submits the exact nested path %s",
    async (selectedPath) => {
      useWorkflowStore.setState({ activeProjectName: "project" });
      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        let data: unknown = {};
        if (url.includes("/slideshow/project-videos")) {
          data = {
            videos: videoPaths.map((path) => ({
              name: "clip.mp4",
              path,
              full_path: `videos/${path}`,
            })),
          };
        } else if (url.includes("/slideshow/images")) {
          data = { images: [{ name: "photo.jpg" }] };
        } else if (url.includes("/slideshow/render-v2")) {
          // Stop before polling; this test exercises the submitted request.
          return { ok: false, status: 503 } as Response;
        }
        return { ok: true, json: async () => data } as Response;
      });
      vi.stubGlobal("fetch", fetchMock);

      render(
        <MemoryRouter>
          <SlideshowPage />
        </MemoryRouter>,
      );
      await screen.findAllByAltText("photo.jpg");
      fireEvent.click(screen.getByRole("button", { name: "Add All" }));
      fireEvent.click(screen.getByRole("button", { name: "Video" }));
      await screen.findByRole("option", { name: selectedPath });

      for (const path of videoPaths) {
        const option = screen.getByRole("option", {
          name: path,
        }) as HTMLOptionElement;
        expect(option.value).toBe(path);
      }
      fireEvent.change(
        screen.getByRole("combobox", { name: "Block 2 video" }),
        { target: { value: selectedPath } },
      );
      fireEvent.click(screen.getByRole("button", { name: "Render Slideshow" }));

      await waitFor(() => {
        const call = fetchMock.mock.calls.find(([url]) =>
          String(url).includes("/slideshow/render-v2"),
        );
        expect(call).toBeDefined();
      });
      const call = vi
        .mocked(globalThis.fetch)
        .mock.calls.find(([url]) =>
          String(url).includes("/slideshow/render-v2"),
        )!;
      const body = JSON.parse(String(call[1]?.body));
      expect(body.block2).toEqual({
        source: selectedPath,
        source_type: "video",
        duration: 3,
      });
    },
  );
});

describe("Slideshow fan-page render poller", () => {
  function mockFetch(jobBody: unknown) {
    return vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let data: unknown = {};
      if (url.includes("/slideshow/project-videos")) {
        data = {
          videos: videoPaths.map((path) => ({
            name: "clip.mp4",
            path,
            full_path: `videos/${path}`,
          })),
        };
      } else if (url.includes("/slideshow/images")) {
        data = { images: [{ name: "photo.jpg" }] };
      } else if (url.includes("/slideshow/render-v2")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ job_id: "j1" }),
        } as Response;
      } else if (url.includes("/slideshow/job/")) {
        return { ok: true, status: 200, json: async () => jobBody } as Response;
      }
      return { ok: true, json: async () => data } as Response;
    });
  }

  const jobCalls = (fetchMock: ReturnType<typeof mockFetch>) =>
    fetchMock.mock.calls.filter(([url]) =>
      String(url).includes("/slideshow/job/j1"),
    );

  // Set up with real timers, then switch to fake timers just before Render so
  // testing-library's async queries above keep working.
  async function startFanPageRender(jobBody: unknown) {
    useWorkflowStore.setState({ activeProjectName: "project" });
    const fetchMock = mockFetch(jobBody);
    vi.stubGlobal("fetch", fetchMock);
    const view = render(
      <MemoryRouter>
        <SlideshowPage />
      </MemoryRouter>,
    );
    await screen.findAllByAltText("photo.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Add All" }));
    fireEvent.click(screen.getByRole("button", { name: "Video" }));
    await screen.findByRole("option", { name: videoPaths[0] });
    fireEvent.change(screen.getByRole("combobox", { name: "Block 2 video" }), {
      target: { value: videoPaths[0] },
    });

    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("button", { name: "Render Slideshow" }));
    await vi.advanceTimersByTimeAsync(0);
    return { view, fetchMock };
  }

  it("stops polling the job after a project switch", async () => {
    const { fetchMock } = await startFanPageRender({ status: "running" });

    await vi.advanceTimersByTimeAsync(1000);
    expect(jobCalls(fetchMock).length).toBeGreaterThan(0);
    const before = jobCalls(fetchMock).length;

    act(() => {
      useWorkflowStore.setState({ activeProjectName: "other-project" });
    });
    await vi.advanceTimersByTimeAsync(3000);
    expect(jobCalls(fetchMock)).toHaveLength(before);
  });

  it("stops polling the job after unmount", async () => {
    const { view, fetchMock } = await startFanPageRender({ status: "running" });

    await vi.advanceTimersByTimeAsync(1000);
    expect(jobCalls(fetchMock).length).toBeGreaterThan(0);
    const before = jobCalls(fetchMock).length;

    view.unmount();
    await vi.advanceTimersByTimeAsync(3000);
    expect(jobCalls(fetchMock)).toHaveLength(before);
  });

  it("clears the poller on not_found without a success notification", async () => {
    const notify = vi.fn();
    useWorkflowStore.setState({ addNotification: notify });
    const { fetchMock } = await startFanPageRender({ status: "not_found" });

    // act() flushes React's scheduled re-render, which fake timers would otherwise hold.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(jobCalls(fetchMock)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Rendering..." })).toBeNull();
    expect(notify).not.toHaveBeenCalledWith("success", expect.anything());

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(jobCalls(fetchMock)).toHaveLength(1);
  });
});

// ── Render polling ──
// GET /api/slideshow/job/{id} answers 200 {status: 'not_found'} once the server
// lost the in-memory job (a restart), and a 500 while it is unhealthy. Both are
// terminal: the poller stops, the rendering flag drops and the operator is told.
const errorNotifications = () =>
  useWorkflowStore.getState().notifications.filter((n) => n.type === 'error').map((n) => n.message);

const json = (data: unknown) => ({ ok: true, status: 200, json: async () => data }) as Response;

function stubRenderFetch(opts: { poll: () => Response; holdPost?: (release: () => void) => void }) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/slideshow/project-videos')) return json({ videos: [{ name: 'clip.mp4', path: 'clip.mp4', full_path: 'videos/clip.mp4' }] });
    if (url.includes('/slideshow/images')) return json({ images: [{ name: 'photo.jpg', path: 'photos/photo.jpg' }] });
    if (url.includes('/slideshow/captions')) {
      return json({ sources: [{ username: 'bank', csv_path: 'bank.csv', count: 3, captions: [
        { text: 'one', video_id: '1', video_url: 'https://example.com/1' },
        { text: 'two', video_id: '2', video_url: 'https://example.com/2' },
        { text: 'three', video_id: '3', video_url: 'https://example.com/3' },
      ] }] });
    }
    if (url.includes('/slideshow/render-meme') || url.includes('/slideshow/render-v2')) {
      if (opts.holdPost) {
        return new Promise<Response>((resolve) => { opts.holdPost!(() => resolve(json({ job_id: 'job-1' }))); });
      }
      return json({ job_id: 'job-1' });
    }
    if (/\/slideshow\/job\//.test(url)) return opts.poll();
    return json({});
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

async function renderMemeReady() {
  render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
  await screen.findAllByAltText('photo.jpg');
  fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
  fireEvent.click(screen.getByRole('button', { name: /Meme/ }));
  fireEvent.click(await screen.findByRole('button', { name: /@bank/ }));
}

async function renderFanPageReady() {
  render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
  await screen.findAllByAltText('photo.jpg');
  fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
  fireEvent.click(screen.getByRole('button', { name: 'Video' }));
  await screen.findByRole('option', { name: 'clip.mp4' });
  fireEvent.change(screen.getByRole('combobox', { name: 'Block 2 video' }), { target: { value: 'clip.mp4' } });
}

describe('Slideshow render polling ends on a lost or failing job', () => {
  it('re-enables Render and shows an error when the meme job is not_found', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    let polls = 0;
    const fetchMock = stubRenderFetch({ poll: () => { polls += 1; return json({ status: 'not_found', message: '' }); } });
    await renderMemeReady();

    fireEvent.click(screen.getByRole('button', { name: /^Render \d+ Meme/ }));
    await waitFor(() => { expect(screen.getByRole('button', { name: 'Rendering...' })).toBeTruthy(); });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Render \d+ Meme/ })).toBeTruthy();
      expect(screen.getByRole('button', { name: /^Render \d+ Meme/ }).hasAttribute('disabled')).toBe(false);
    }, { timeout: 4000 });
    expect(errorNotifications().some((m) => /not found/i.test(m))).toBe(true);

    // The interval is gone: no further polls once the job was reported missing.
    const pollsAtStop = polls;
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });
    expect(polls).toBe(pollsAtStop);
    expect(fetchMock.mock.calls.filter(([url]) => /\/slideshow\/job\//.test(String(url))).length).toBe(pollsAtStop);
  });

  it('ends the meme poll and shows an error when the job poll is not OK', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    let polls = 0;
    stubRenderFetch({ poll: () => { polls += 1; return { ok: false, status: 500 } as Response; } });
    await renderMemeReady();

    fireEvent.click(screen.getByRole('button', { name: /^Render \d+ Meme/ }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Render \d+ Meme/ }).hasAttribute('disabled')).toBe(false);
    }, { timeout: 4000 });
    expect(errorNotifications().some((m) => /500/.test(m))).toBe(true);
    const pollsAtStop = polls;
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });
    expect(polls).toBe(pollsAtStop);
  });

  it('does not leave memeRendering true when the project changes before the POST resolves', async () => {
    useWorkflowStore.setState({ activeProjectName: 'first-project', notifications: [] });
    let release: (() => void) | null = null;
    const fetchMock = stubRenderFetch({
      poll: () => json({ status: 'running' }),
      holdPost: (r) => { release = r; },
    });
    await renderMemeReady();

    fireEvent.click(screen.getByRole('button', { name: /^Render \d+ Meme/ }));
    await waitFor(() => { expect(release).not.toBeNull(); });
    expect(screen.getByRole('button', { name: 'Rendering...' })).toBeTruthy();

    // Switch project while the POST is still in flight, then let it resolve.
    act(() => { useWorkflowStore.setState({ activeProjectName: 'second-project' }); });
    await act(async () => { release!(); });

    // The late response must not start a poller or flag the new project as rendering.
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });
    // memeRendering is false: the button shows its idle label, not "Rendering...".
    expect(screen.queryByRole('button', { name: 'Rendering...' })).toBeNull();
    expect(screen.getByRole('button', { name: /^Render \d+ Meme/ })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url]) => /\/slideshow\/job\//.test(String(url)))).toBe(false);
    expect(errorNotifications()).toEqual([]);
  });

  it('ends the fan-page poll with an error when the job is not_found', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    let polls = 0;
    stubRenderFetch({ poll: () => { polls += 1; return json({ status: 'not_found', message: '' }); } });
    await renderFanPageReady();

    fireEvent.click(screen.getByRole('button', { name: 'Render Slideshow' }));
    await waitFor(() => {
      const button = screen.getByRole('button', { name: 'Render Slideshow' });
      expect(button.hasAttribute('disabled')).toBe(false);
    }, { timeout: 4000 });
    expect(errorNotifications().some((m) => /not found/i.test(m))).toBe(true);
    const pollsAtStop = polls;
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });
    expect(polls).toBe(pollsAtStop);
  });

  it('ends the fan-page poll with an error when the job poll is not OK', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    let polls = 0;
    stubRenderFetch({ poll: () => { polls += 1; return { ok: false, status: 500 } as Response; } });
    await renderFanPageReady();

    fireEvent.click(screen.getByRole('button', { name: 'Render Slideshow' }));
    await waitFor(() => {
      const button = screen.getByRole('button', { name: 'Render Slideshow' });
      expect(button.hasAttribute('disabled')).toBe(false);
    }, { timeout: 4000 });
    expect(errorNotifications().some((m) => /500/.test(m))).toBe(true);
    const pollsAtStop = polls;
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });
    expect(polls).toBe(pollsAtStop);
  });

  // A slow poll started while the job was running can resolve after a newer
  // tick has already seen complete and stopped the poller. The late response
  // must be ignored: the UI stays on the terminal (complete) state.
  it("keeps complete state when a stale running poll resolves after it", async () => {
    const notify = vi.fn();
    useWorkflowStore.setState({ activeProjectName: "project", addNotification: notify, notifications: [] });
    let pollCount = 0;
    let resolveSlow: ((res: Response) => void) | null = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/slideshow/project-videos")) {
        return json({ videos: [{ name: "clip.mp4", path: videoPaths[0], full_path: `videos/${videoPaths[0]}` }] });
      }
      if (url.includes("/slideshow/images")) {
        return json({ images: [{ name: "photo.jpg", path: "photos/photo.jpg" }] });
      }
      if (url.includes("/slideshow/render-v2")) {
        return json({ job_id: "j1" });
      }
      if (url.includes("/slideshow/job/")) {
        pollCount += 1;
        if (pollCount === 1) {
          // First tick hangs; the second completes; the stale tick resolves last.
          return new Promise<Response>((resolve) => { resolveSlow = resolve; });
        }
        if (pollCount === 2) return json({ status: "complete", progress: 100 });
        return json({ status: "running", progress: 30, message: "" });
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
    await screen.findAllByAltText("photo.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Add All" }));
    fireEvent.click(screen.getByRole("button", { name: "Video" }));
    await screen.findByRole("option", { name: videoPaths[0] });
    fireEvent.change(screen.getByRole("combobox", { name: "Block 2 video" }), { target: { value: videoPaths[0] } });

    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("button", { name: "Render Slideshow" }));
    await vi.advanceTimersByTimeAsync(0);

    // Tick 1 issues and hangs; tick 2 sees complete and stops the poller.
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(pollCount).toBe(2);

    // The stale first tick now resolves running, after complete already showed.
    await act(async () => {
      resolveSlow!(json({ status: "running", progress: 30, message: "" }));
      await vi.advanceTimersByTimeAsync(0);
    });

    // The UI stays on complete: no progress block came back.
    expect(screen.getByText("Render complete!")).toBeTruthy();
    expect(screen.queryByText(/Processing\.\.\./)).toBeNull();
    expect(notify).toHaveBeenCalledTimes(1);
    expect(notify).toHaveBeenCalledWith("success", "Slideshow render complete!");

    // No further polling happens.
    const pollsAtStop = pollCount;
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(pollCount).toBe(pollsAtStop);
  });

  // Same stale-tick scenario for the meme batch poller: the late running
  // response must not bring the batch progress bar back after completion.
  it("keeps the meme batch complete state when a stale running poll resolves after it", async () => {
    const notify = vi.fn();
    useWorkflowStore.setState({ activeProjectName: "project", addNotification: notify, notifications: [] });
    let pollCount = 0;
    let resolveSlow: ((res: Response) => void) | null = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/slideshow/project-videos")) {
        return json({ videos: [{ name: "clip.mp4", path: videoPaths[0], full_path: `videos/${videoPaths[0]}` }] });
      }
      if (url.includes("/slideshow/images")) {
        return json({ images: [{ name: "photo.jpg", path: "photos/photo.jpg" }] });
      }
      if (url.includes("/slideshow/captions")) {
        return json({ sources: [{ username: "bank", csv_path: "bank.csv", count: 3, captions: [
          { text: "one", video_id: "1", video_url: "https://example.com/1" },
          { text: "two", video_id: "2", video_url: "https://example.com/2" },
          { text: "three", video_id: "3", video_url: "https://example.com/3" },
        ] }] });
      }
      if (url.includes("/slideshow/render-meme")) {
        return json({ job_id: "j1" });
      }
      if (url.includes("/slideshow/job/")) {
        pollCount += 1;
        if (pollCount === 1) {
          return new Promise<Response>((resolve) => { resolveSlow = resolve; });
        }
        if (pollCount === 2) return json({ status: "complete", progress: 100, batch_size: 1, completed: 1, items: [] });
        return json({ status: "running", progress: 30, message: "" });
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
    await screen.findAllByAltText("photo.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Add All" }));
    fireEvent.click(screen.getByRole("button", { name: /Meme/ }));
    fireEvent.click(await screen.findByRole("button", { name: /@bank/ }));

    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("button", { name: /^Render \d+ Meme/ }));
    await vi.advanceTimersByTimeAsync(0);

    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(pollCount).toBe(2);

    await act(async () => {
      resolveSlow!(json({ status: "running", progress: 30, message: "" }));
      await vi.advanceTimersByTimeAsync(0);
    });

    // The progress bar stays gone and the button keeps its idle label.
    expect(screen.queryByText(/Processing\.\.\./)).toBeNull();
    expect(screen.getByRole("button", { name: /^Render \d+ Meme/ })).toBeTruthy();
    expect(notify).toHaveBeenCalledTimes(1);
    expect(notify).toHaveBeenCalledWith("success", expect.stringContaining("Batch complete"));

    const pollsAtStop = pollCount;
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(pollCount).toBe(pollsAtStop);
  });
});

// ── Mood filter with no matches ──
// A selected caption source caps the batch to its filtered caption count,
// including 0: a mood that matches nothing must disable the render button and
// keep the batch count at 0, never fall back to the full batch size.
async function renderMemeReadyWithMatches() {
  render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
  await screen.findAllByAltText('photo.jpg', {}, { timeout: 4000 });
  fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
  fireEvent.click(screen.getByRole('button', { name: /Meme/ }));
  fireEvent.click(await screen.findByRole('button', { name: /@bank/ }, { timeout: 4000 }));
}

describe('Slideshow mood filter with no matching captions', () => {
  it('disables the render button and shows batch 0 when the mood matches nothing', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/slideshow/project-videos')) return json({ videos: [] });
      if (url.includes('/slideshow/images')) return json({ images: [{ name: 'photo.jpg', path: 'photos/photo.jpg' }] });
      if (url.includes('/slideshow/captions')) {
        return json({ sources: [{ username: 'bank', csv_path: 'bank.csv', count: 3, captions: [
          { text: 'one', video_id: '1', video_url: 'https://example.com/1', mood: 'sad' },
          { text: 'two', video_id: '2', video_url: 'https://example.com/2', mood: 'sad' },
          { text: 'three', video_id: '3', video_url: 'https://example.com/3', mood: 'sad' },
        ] }] });
      }
      return json({});
    });
    vi.stubGlobal('fetch', fetchMock);

    await renderMemeReadyWithMatches();
    // With no mood filter the batch is capped to the source's caption count.
    expect(screen.getByRole('button', { name: 'Render 3 Memes' })).toBeTruthy();
    // Pick a mood with zero matches ('hype' is not among the captions' moods).
    fireEvent.click(screen.getByRole('button', { name: 'hype' }));
    expect(screen.getByText('0 captions available')).toBeTruthy();
    const button = screen.getByRole('button', { name: 'Render 0 Memes' });
    expect(button.hasAttribute('disabled')).toBe(true);
    // The old bug posted the full batch size anyway; nothing may be posted now.
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/slideshow/render-meme'))).toBe(false);
    fireEvent.click(button);
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/slideshow/render-meme'))).toBe(false);
    // The "Capped to N" warning only renders when there are matching captions.
    expect(screen.queryByText(/Capped to/)).toBeNull();
  }, 30000);

  it('keeps the batch capped to matching captions when the mood matches some', async () => {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/slideshow/project-videos')) return json({ videos: [] });
      if (url.includes('/slideshow/images')) return json({ images: [{ name: 'photo.jpg', path: 'photos/photo.jpg' }] });
      if (url.includes('/slideshow/captions')) {
        return json({ sources: [{ username: 'bank', csv_path: 'bank.csv', count: 3, captions: [
          { text: 'one', video_id: '1', video_url: 'https://example.com/1', mood: 'sad' },
          { text: 'two', video_id: '2', video_url: 'https://example.com/2', mood: 'sad' },
          { text: 'three', video_id: '3', video_url: 'https://example.com/3', mood: 'hype' },
        ] }] });
      }
      return json({});
    });
    vi.stubGlobal('fetch', fetchMock);

    await renderMemeReadyWithMatches();
    fireEvent.click(screen.getByRole('button', { name: 'sad' }));
    expect(screen.getByRole('button', { name: 'Render 2 Memes' })).toBeTruthy();
    expect(screen.getByText('Capped to 2 (available captions)')).toBeTruthy();
  }, 30000);
});
