# Hide only render output names in the Block 2 project-video listing

- time: 21:05
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/930-6f972e
- type: bug fix
- area: routers/slideshow.py

`list_project_videos` skipped a clip when `"slideshow" in str(p.relative_to(video_dir))`,
which tested every path component. A generated clip under any provider, prompt,
recipe or project folder whose name merely contains the word (for example
`videos/hailuo/coffee-slideshow-loop/clip.mp4`) was dropped from the Block 2
video picker. The filter now matches the file name only against the render output
prefixes (`slideshow_`, `meme_`, `broll_montage_`), held in
`_HIDDEN_PROJECT_VIDEO_PREFIXES`, so directory components are ignored.

`tests/test_slideshow_nested_video_paths.py` adds
`test_listing_hides_only_render_output_names_not_folder_names`, which creates
`prov/slideshow-prompt/a.mp4` beside `slideshow_ab12.mp4`, `meme_ab12_001.mp4`
and `broll_montage_ab12.mp4` under a temp projects dir and asserts only the
first is listed. Verified with
`PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q tests/test_slideshow_nested_video_paths.py`.
