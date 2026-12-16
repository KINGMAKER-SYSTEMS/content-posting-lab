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
