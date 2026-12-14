time: [18:09] [12-14-26]
agent: [ocean-antigravity]
worktree: [693-309cee]
type: [fix]
area: [backend]

services/cropper.py: crop_to_916 now opens input images inside a `with` block,
applies ImageOps.exif_transpose before cropping, and converts non-RGB/L modes
(such as RGBA and P) to RGB before saving JPEG outputs. Tests added in
tests/test_cropper.py.
