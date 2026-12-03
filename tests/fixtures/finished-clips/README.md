# Silent finished-clip fixture

`silent-h264-1080x1920-6s.mp4` is a synthetic silent clip committed so
`tests/test_finished_clips.py` can run real ffprobe, ordinal intake,
authenticated download and readback on every machine.

It is six seconds of black video: 1080x1920, one H.264 stream, no audio
stream, in an MP4 container. ffprobe reports duration `6.000000`.

sha256: `700bc7eae8a141540699e90c79e3910e7f2e585a0d38e5f48d2cef6939309115`

This file is not the booked burnt-mill custody body
`3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43`.
A passing probe of this fixture does not prove those custody bytes.
The custody file stays outside the repo. Check it only by setting
`FINISHED_CLIP_CUSTODY_DIR` to a directory that contains
`3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43.mp4`.

## Regenerate

Another ffmpeg build can change the bytes. After regenerating, replace the
sha256 above with the new digest. Do not copy a custody clip into this path.

```bash
ffmpeg -nostdin -y -hide_banner -loglevel error \
  -f lavfi -i 'color=c=black:s=1080x1920:r=1:d=6' \
  -c:v libx264 -preset ultrafast -crf 51 -pix_fmt yuv420p -an \
  -movflags +faststart \
  tests/fixtures/finished-clips/silent-h264-1080x1920-6s.mp4
```
