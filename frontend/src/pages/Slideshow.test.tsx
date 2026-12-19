import { afterEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { SlideshowPage } from "./Slideshow";
import { useWorkflowStore } from "../stores/workflowStore";
import type { BatchJobStatus, SlideshowFormat } from "../types/api";

// handleRender awaits captureTextOverlay before POSTing. Hold that promise so a
// test can switch project (or start a newer render) while the overlay is being
// captured. Defaults to resolving at once for every other test.
const overlayCapture = vi.hoisted(() => ({
  hold: false,
  release: null as null | ((png: string | null) => void),
}));
vi.mock("../lib/textOverlay", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("../lib/textOverlay")>();
  return {
    ...actual,
    captureTextOverlay: () => {
      if (!overlayCapture.hold) {
        return Promise.resolve("data:image/png;base64,AAAA");
      }
      return new Promise<string | null>((resolve) => {
        overlayCapture.release = resolve;
      });
    },
  };
});

const videoPaths = [
  "provider/prompt-one/clip.mp4",
  "provider/prompt-two/clip.mp4",
];

const realAddNotification = useWorkflowStore.getState().addNotification;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  overlayCapture.hold = false;
  overlayCapture.release = null;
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

// ── Format presets and Send to Burn ──
// These cover the paths the render tests above do not reach: handleSaveFormat's
// mode-dependent POST body, handleLoadFormat applying a stored config, the
// sanitized DELETE, and sendToBurn priming the Burn selection.
type FetchInput = RequestInfo | URL;
const callsTo = (fetchMock: { mock: { calls: unknown[][] } }, marker: string, method?: string) =>
  fetchMock.mock.calls.filter(([url, init]) => {
    if (!String(url).includes(marker)) return false;
    return method ? (init as RequestInit | undefined)?.method === method : true;
  });
const sentJson = (call: unknown[] | undefined) =>
  JSON.parse(String((call?.[1] as RequestInit | undefined)?.body));

const formatImages = [
  { name: 'photo.jpg', path: 'photos/photo.jpg' },
  { name: 'other.jpg', path: 'photos/other.jpg' },
];

const memeFormats: SlideshowFormat[] = [
  {
    name: 'Weeknight Memes',
    mode: 'meme',
    created_at: '2026-05-01T00:00:00Z',
    config: {
      images: ['other.jpg'],
      duration: 6,
      shuffle_speed: 0.5,
      audio: 'track.mp3',
      caption_source: 'bank',
      caption_mood: 'hype',
      batch_size: 12,
    },
  },
  {
    // A saved preset whose audio was never a string: loading it clears the audio
    // and the mood rather than carrying over whatever was selected before.
    name: 'Quiet Memes',
    mode: 'meme',
    created_at: '2026-05-02T00:00:00Z',
    config: { images: ['photo.jpg'], duration: 7, audio: null, caption_source: 'bank' },
  },
];

const fanPageFormat: SlideshowFormat = {
  name: 'Launch Teaser',
  mode: 'fan-page',
  created_at: '2026-05-03T00:00:00Z',
  config: {
    images: ['other.jpg'],
    duration: 5,
    shuffle_speed: 0.6,
    audio: 'track.mp3',
    b1_caption: 'Big news',
    b1_font_file: 'Impact.ttf',
    b1_font_size: 48,
    b1_text_x: 50,
    b1_text_y: 15,
    block2: { source: 'provider/clip.mp4', source_type: 'video', duration: 4 },
  },
};

function stubFormatFetch(opts: {
  formats?: unknown[];
  saveStatus?: number;
  save?: () => void;
  audio?: unknown[];
}) {
  const fetchMock = vi.fn(async (input: FetchInput, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';
    if (url.includes('/slideshow/images')) return json({ images: formatImages });
    if (url.includes('/slideshow/project-videos')) {
      return json({ videos: [{ name: 'clip.mp4', path: 'provider/clip.mp4', full_path: 'videos/provider/clip.mp4' }] });
    }
    if (url.includes('/slideshow/audio')) return json({ audio: opts.audio ?? [] });
    if (url.includes('/slideshow/captions')) {
      return json({ sources: [{ username: 'bank', csv_path: 'bank.csv', count: 3, captions: [
        { text: 'one', video_id: '1', video_url: 'https://example.com/1', mood: 'hype' },
        { text: 'two', video_id: '2', video_url: 'https://example.com/2', mood: 'sad' },
        { text: 'three', video_id: '3', video_url: 'https://example.com/3' },
      ] }] });
    }
    if (url.includes('/slideshow/formats') && method === 'GET') return json({ formats: opts.formats ?? [] });
    if (url.includes('/slideshow/formats') && method === 'POST') {
      opts.save?.();
      return { ok: (opts.saveStatus ?? 200) < 400, status: opts.saveStatus ?? 200, json: async () => ({}) } as Response;
    }
    if (url.includes('/slideshow/formats/') && method === 'DELETE') return json({ ok: true });
    return json({});
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

// The page's <Label>s have no `for`/id, so the number inputs are reached by
// their current value instead of getByLabelText.
const numberInputWithValue = (value: string) => {
  const input = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="number"]'))
    .find((el) => el.value === value);
  expect(input, `no number input with value ${value}`).toBeDefined();
  return input!;
};

async function renderSlideshow() {
  useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
  render(<MemoryRouter><SlideshowPage /></MemoryRouter>);
  await screen.findAllByAltText('photo.jpg');
}

const formatPosts = (fetchMock: ReturnType<typeof stubFormatFetch>) =>
  callsTo(fetchMock, '/slideshow/formats', 'POST');

async function saveFormatAs(name: string) {
  fireEvent.click(screen.getByRole('button', { name: /Save Format/ }));
  const input = screen.getByPlaceholderText('Format name...');
  fireEvent.change(input, { target: { value: name } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByPlaceholderText('Format name...')).toBeNull());
}

describe('Slideshow format presets', () => {
  it('saves a meme preset with the caption source, mood and batch size', async () => {
    const fetchMock = stubFormatFetch({});
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: 'Meme' }));
    fireEvent.click(await screen.findByRole('button', { name: /@bank/ }));
    fireEvent.click(screen.getByRole('button', { name: 'hype' }));
    fireEvent.change(numberInputWithValue('5'), { target: { value: '12' } });

    await saveFormatAs('  Weekend Memes  ');

    expect(formatPosts(fetchMock)).toHaveLength(1);
    const body = sentJson(formatPosts(fetchMock)[0]);
    expect(body).toMatchObject({ project: 'project', name: 'Weekend Memes', mode: 'meme' });
    expect(body.config).toEqual({
      images: ['photo.jpg', 'other.jpg'],
      duration: 8,
      shuffle_speed: 0.4,
      audio: null,
      caption_source: 'bank',
      caption_mood: 'hype',
      batch_size: 12,
    });
    expect(body.config).not.toHaveProperty('b1_caption');
    expect(body.config).not.toHaveProperty('block2');
  });

  it('saves a fan-page preset with the caption, font and block 2 instead', async () => {
    const fetchMock = stubFormatFetch({ audio: [{ name: 'track.mp3', path: 'audio/track.mp3' }] });
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.change(numberInputWithValue('8'), { target: { value: '5' } });
    fireEvent.change(screen.getByPlaceholderText('Enter caption text (optional)...'), { target: { value: 'Big news' } });
    fireEvent.change(numberInputWithValue('32'), { target: { value: '48' } });
    fireEvent.click(screen.getByRole('button', { name: 'top' }));
    fireEvent.click(screen.getByText('track.mp3'));
    fireEvent.click(screen.getByRole('button', { name: 'Video' }));
    await screen.findByRole('option', { name: 'provider/clip.mp4' });
    fireEvent.change(screen.getByRole('combobox', { name: 'Block 2 video' }), { target: { value: 'provider/clip.mp4' } });

    await saveFormatAs('Launch Teaser');

    const body = sentJson(formatPosts(fetchMock)[0]);
    expect(body).toMatchObject({ project: 'project', name: 'Launch Teaser', mode: 'fan-page' });
    expect(body.config).toEqual({
      images: ['photo.jpg', 'other.jpg'],
      duration: 5,
      shuffle_speed: 0.4,
      audio: 'track.mp3',
      b1_caption: 'Big news',
      b1_font_file: 'TikTokSans16pt-Bold.ttf',
      b1_font_size: 48,
      b1_text_x: 50,
      b1_text_y: 15,
      block2: { source: 'provider/clip.mp4', source_type: 'video', duration: 3 },
    });
    expect(body.config).not.toHaveProperty('caption_source');
    expect(body.config).not.toHaveProperty('batch_size');
  });

  it('keeps the save form open and reports the error when the save fails', async () => {
    stubFormatFetch({ saveStatus: 500 });
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: /Save Format/ }));
    fireEvent.change(screen.getByPlaceholderText('Format name...'), { target: { value: 'Broken' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => { expect(errorNotifications().some((m) => /500/.test(m))).toBe(true); });
    expect(screen.getByPlaceholderText('Format name...')).toBeTruthy();
    expect((screen.getByPlaceholderText('Format name...') as HTMLInputElement).value).toBe('Broken');
  });

  it('applies a saved meme preset to the picker, caption, mood and batch state', async () => {
    stubFormatFetch({ formats: memeFormats });
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: 'Meme' }));
    fireEvent.click(await screen.findByRole('button', { name: /@bank/ }));
    fireEvent.click(screen.getByRole('button', { name: 'sad' }));

    fireEvent.click(screen.getByRole('button', { name: 'Weeknight Memes' }));

    // One image (other.jpg), 6s per image, 0.5s/frame, from @bank, mood hype, batch of 12.
    expect(screen.getByText('Images: 1 selected, 6s, 0.5s/frame')).toBeTruthy();
    expect(screen.getByText('Captions: @bank (hype)')).toBeTruthy();
    // One image is selected, so the effective batch is 1 of the 12 asked for.
    expect(screen.getByText('Batch: 1 video')).toBeTruthy();
    expect(numberInputWithValue('12').closest('div')?.textContent).toContain('How many to render');
    expect(screen.getByRole('button', { name: 'Render 1 Meme' })).toBeTruthy();
    expect(useWorkflowStore.getState().notifications.some((n) => n.message === 'Loaded format: Weeknight Memes')).toBe(true);
  });

  it('clears the audio and mood when the saved audio is not a string', async () => {
    stubFormatFetch({
      formats: memeFormats,
      audio: [{ name: 'track.mp3', path: 'audio/track.mp3' }],
    });
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: 'Meme' }));
    fireEvent.click(await screen.findByRole('button', { name: /@bank/ }));
    fireEvent.click(screen.getByRole('button', { name: 'sad' }));
    fireEvent.click(screen.getByText('track.mp3'));
    expect(screen.getByText('Sound: track.mp3')).toBeTruthy();
    expect(screen.getByText('Captions: @bank (sad)')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Quiet Memes' }));

    expect(screen.getByText('Sound: none')).toBeTruthy();
    expect(screen.getByText('Captions: @bank')).toBeTruthy();
    // duration applied; the missing shuffle_speed keeps the default 0.4s/frame.
    expect(screen.getByText('Images: 1 selected, 7s, 0.4s/frame')).toBeTruthy();
  });

  it('applies a saved fan-page preset to the caption, font, position and block 2', async () => {
    stubFormatFetch({
      formats: [fanPageFormat],
      audio: [{ name: 'track.mp3', path: 'audio/track.mp3' }],
    });
    await renderSlideshow();
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByText('track.mp3'));
    fireEvent.change(screen.getByPlaceholderText('Enter caption text (optional)...'), { target: { value: 'old words' } });

    fireEvent.click(screen.getByRole('button', { name: 'Launch Teaser' }));

    // The mode toggle follows the preset; fan-page is the active one.
    expect(screen.getByRole('button', { name: 'Render Slideshow' })).toBeTruthy();
    expect(screen.getByText('Block 1: 1 images, 5s, 0.6s/frame + caption')).toBeTruthy();
    expect(screen.getByText('Block 2: provider/clip.mp4 (video), 4s')).toBeTruthy();
    expect(screen.getByText('Audio: track.mp3')).toBeTruthy();
    expect((screen.getByPlaceholderText('Enter caption text (optional)...') as HTMLTextAreaElement).value).toBe('Big news');
    expect(numberInputWithValue('48').closest('div')?.textContent).toContain('Font Size');
    // x=50, y=15 is the "top" quick position (the active variant carries bg-primary).
    expect(screen.getByRole('button', { name: 'top' }).className).toContain('bg-primary');
    expect(screen.getByRole('button', { name: 'center' }).className).not.toContain('bg-primary');
  });

  it('sanitizes the preset name before DELETE', async () => {
    const fetchMock = stubFormatFetch({ formats: [{ ...fanPageFormat, name: 'Launch Teaser (v2)' }] });
    await renderSlideshow();
    await screen.findByRole('button', { name: 'Launch Teaser (v2)' });

    const row = screen.getByRole('button', { name: 'Launch Teaser (v2)' }).parentElement!;
    fireEvent.click(row.querySelector('button[class*="hover:text-red-500"]')!);

    await waitFor(() => {
      expect(callsTo(fetchMock, '/slideshow/formats/', 'DELETE')).toHaveLength(1);
    });
    const call = callsTo(fetchMock, '/slideshow/formats/', 'DELETE')[0];
    expect(String(call[0])).toContain('/api/slideshow/formats/Launch_Teaser__v2_?project=project');
  });
});

describe('Slideshow Use in Burn', () => {
  const completeJob: BatchJobStatus = {
    status: 'complete',
    progress: 100,
    message: '',
    batch_size: 2,
    completed: 2,
    items: [
      { index: 0, status: 'complete', output: 'meme-0.mp4' },
      { index: 1, status: 'complete', output: 'meme-1.mp4' },
    ],
  };

  function stubBurnFetch(poll: () => Response) {
    const fetchMock = vi.fn(async (input: FetchInput) => {
      const url = String(input);
      if (url.includes('/slideshow/images')) return json({ images: [{ name: 'photo.jpg', path: 'photos/photo.jpg' }] });
      if (url.includes('/slideshow/captions')) {
        return json({ sources: [{ username: 'bank', csv_path: 'bank.csv', count: 3, captions: [
          { text: 'one', video_id: '1', video_url: 'https://example.com/1' },
          { text: 'two', video_id: '2', video_url: 'https://example.com/2' },
          { text: 'three', video_id: '3', video_url: 'https://example.com/3' },
        ] }] });
      }
      if (url.includes('/slideshow/render-meme')) return json({ job_id: 'job-1' });
      if (/\/slideshow\/job\//.test(url)) return poll();
      return json({});
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  async function renderMemeWithOutputs(poll: () => Response = () => json(completeJob)) {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    stubBurnFetch(poll);
    // The hand-off is a navigate('/captions/burn'); with no route for it in this router
    // the page stays mounted, so the probe is how the navigation is observed.
    const paths: string[] = [];
    function LocationProbe() {
      paths.push(useLocation().pathname);
      return null;
    }
    render(
      <MemoryRouter initialEntries={['/slideshow']}>
        <LocationProbe />
        <SlideshowPage />
      </MemoryRouter>,
    );
    const location = {
      get path() { return paths[paths.length - 1]; },
    };
    await screen.findAllByAltText('photo.jpg');
    fireEvent.click(screen.getByRole('button', { name: 'Add All' }));
    fireEvent.click(screen.getByRole('button', { name: /Meme/ }));
    fireEvent.click(await screen.findByRole('button', { name: /@bank/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Render \d+ Meme/ }));
    return location;
  }

  it('primes the Burn selection with the outputs and caption source, then navigates to /captions/burn', async () => {
    useWorkflowStore.setState({ burnSelection: { videoPaths: ['videos/stale.mp4'], captionSource: 'old' } });
    const location = await renderMemeWithOutputs();
    await screen.findByRole('button', { name: 'Use in Burn' }, { timeout: 4000 });
    expect(location.path).toBe('/slideshow');

    fireEvent.click(screen.getByRole('button', { name: 'Use in Burn' }));

    const selection = useWorkflowStore.getState().burnSelection;
    expect(selection.videoPaths).toEqual(['videos/slideshow/meme-0.mp4', 'videos/slideshow/meme-1.mp4']);
    expect(selection.captionSource).toBe('bank');
    await waitFor(() => { expect(location.path).toBe('/captions/burn'); });
  });

  it('notifies and stays put when there are no videos to send', async () => {
    useWorkflowStore.setState({ burnSelection: { videoPaths: [], captionSource: null } });
    // The batch completes with every item failed, so there is no output to send
    // and the page never offers the button.
    const location = await renderMemeWithOutputs(() => json({
      ...completeJob,
      completed: 0,
      items: [
        { index: 0, status: 'error', error: 'render failed' },
        { index: 1, status: 'error', error: 'render failed' },
      ],
    }));
    await waitFor(() => {
      expect(useWorkflowStore.getState().notifications.some((n) => n.message === 'Batch complete: 0/2 rendered')).toBe(true);
    }, { timeout: 4000 });
    expect(screen.queryByRole('button', { name: 'Use in Burn' })).toBeNull();
    expect(location.path).toBe('/slideshow');
    expect(useWorkflowStore.getState().burnSelection).toEqual({ videoPaths: [], captionSource: null });
  });
});

// The meme batch poller mirrors the fan-page poller: it must stop on a project
// switch and on unmount, not only on a terminal answer.
describe('Slideshow meme batch poller stops', () => {
  const batchPollCalls = (fetchMock: ReturnType<typeof stubRenderFetch>) =>
    fetchMock.mock.calls.filter(([input]) => /\/slideshow\/job\//.test(String(input))).length;

  async function startMemeBatchRender() {
    useWorkflowStore.setState({ activeProjectName: 'project', notifications: [] });
    const fetchMock = stubRenderFetch({ poll: () => json({ status: 'running', progress: 30, message: '' }) });
    await renderMemeReady();
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: /^Render \d+ Meme/ }));
    await vi.advanceTimersByTimeAsync(0);
    return { fetchMock };
  }

  it('stops polling the batch job after a project switch', async () => {
    const { fetchMock } = await startMemeBatchRender();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    const before = batchPollCalls(fetchMock);
    expect(before).toBeGreaterThan(0);

    act(() => { useWorkflowStore.setState({ activeProjectName: 'other-project' }); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(batchPollCalls(fetchMock)).toBe(before);
  });

  it('stops polling the batch job after unmount', async () => {
    const { fetchMock } = await startMemeBatchRender();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    const before = batchPollCalls(fetchMock);
    expect(before).toBeGreaterThan(0);

    cleanup();
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(batchPollCalls(fetchMock)).toBe(before);
  });
});

describe('Slideshow fan-page render superseded during overlay capture', () => {
  it('does not POST render-v2 when the project switches during overlay capture', async () => {
    useWorkflowStore.setState({ activeProjectName: 'first-project', notifications: [] });
    overlayCapture.hold = true;
    const fetchMock = stubRenderFetch({ poll: () => json({ status: 'running' }) });
    await renderFanPageReady();
    fireEvent.change(
      screen.getByPlaceholderText('Enter caption text (optional)...'),
      { target: { value: 'hello' } },
    );

    fireEvent.click(screen.getByRole('button', { name: 'Render Slideshow' }));
    await waitFor(() => { expect(overlayCapture.release).not.toBeNull(); });

    // Switch project while the overlay PNG is still being captured, then let
    // the capture settle. The superseded render must never POST.
    act(() => { useWorkflowStore.setState({ activeProjectName: 'second-project' }); });
    await act(async () => {
      overlayCapture.release!('data:image/png;base64,AAAA');
      await new Promise((r) => setTimeout(r, 50));
    });

    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/slideshow/render-v2'))).toBe(false);
    expect(fetchMock.mock.calls.some(([url]) => /\/slideshow\/job\//.test(String(url)))).toBe(false);
    expect(screen.queryByRole('button', { name: 'Rendering...' })).toBeNull();
    expect(errorNotifications()).toEqual([]);
  });
});
