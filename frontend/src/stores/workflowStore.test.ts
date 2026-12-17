import { beforeEach, describe, expect, it } from 'vitest';
import { useWorkflowStore } from './workflowStore';

describe('primeBurnSelection', () => {
  beforeEach(() => {
    useWorkflowStore.setState({
      burnSelection: { videoPaths: [], captionSource: null },
    });
  });

  it('applies an explicit null caption and keeps a caption omitted from a later update', () => {
    const { primeBurnSelection } = useWorkflowStore.getState();

    primeBurnSelection({ captionSource: 'old-artist' });
    primeBurnSelection({
      videoPaths: ['videos/slideshow/a.mp4'],
      captionSource: null,
    });

    expect(useWorkflowStore.getState().burnSelection).toEqual({
      videoPaths: ['videos/slideshow/a.mp4'],
      captionSource: null,
    });

    primeBurnSelection({ captionSource: 'kept-artist' });
    primeBurnSelection({ videoPaths: ['videos/slideshow/b.mp4'] });

    expect(useWorkflowStore.getState().burnSelection).toEqual({
      videoPaths: ['videos/slideshow/b.mp4'],
      captionSource: 'kept-artist',
    });
  });
});
