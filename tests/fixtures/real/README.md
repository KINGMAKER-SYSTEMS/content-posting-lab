# HDR metadata fixtures

These files exercise real ffprobe and colour-tag restoration. They are not
camera-HDR footage and they are not proof of HDR image quality or phone
display behavior. Missing metadata is not synthesized. Partial or mixed
declared HDR logs `hdr_partial_or_mixed` and still restores each known field.
That diagnostic does not convert the footage to SDR.

## Committed partial and mixed clips (re-tagged SDR footage)

`hdr-pq-bt709-primaries.mp4`, `hdr-pq-absent-primaries.mp4`, and
`hdr-hlg-absent-matrix.mp4` are ordinary SDR footage re-tagged by re-encoding
with `setparams`. They are not camera-HDR footage. The source is
`~/source-archive/lovenightwalks/master-2qo-3600-4500.mp4`, tagged
`bt709/bt709/bt709/tv`. `setparams` changes the frame metadata that libx264
propagates; encoding flags alone can be overridden by it.

```bash
SRC=~/source-archive/lovenightwalks/master-2qo-3600-4500.mp4
cd tests/fixtures/real

# PQ transfer + bt709 primaries/matrix (mixed metadata; preserve the known matrix)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=bt709:color_trc=smpte2084:colorspace=bt709:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart hdr-pq-bt709-primaries.mp4

# PQ transfer + absent primaries/matrix (partial metadata; restore only known fields)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=unknown:color_trc=smpte2084:colorspace=unknown:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart hdr-pq-absent-primaries.mp4

# HLG transfer + absent matrix (partial metadata; restore only known fields)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=unknown:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart hdr-hlg-absent-matrix.mp4
```

Expected input and rendered output tuples (verify with ffprobe below):

| file | color_space | color_transfer | color_primaries | color_range |
|---|---|---|---|---|
| `hdr-pq-bt709-primaries.mp4` | bt709 | smpte2084 | bt709 | tv |
| `hdr-pq-absent-primaries.mp4` | unknown | smpte2084 | unknown | tv |
| `hdr-hlg-absent-matrix.mp4` | unknown | arib-std-b67 | bt2020 | tv |

## Committed synthetic SDR and HLG probe fixtures

`sdr-bt709.mp4`, `sdr-bt2020-primaries-bt709-transfer.mp4`,
`sdr-incomplete-metadata.mp4`, and `hlg-arib-std-b67.mp4` are small lavfi
clips. The SDR clips carry BT.709 or incomplete metadata. The HLG clip is the
same kind of synthetic picture with a complete HLG tuple written by
`setparams`. None of them is a camera capture, a tone-mapped master, or the
re-tagged SDR footage above. Probe-path ffprobe and output-tag checks use
these files by default, so an ordinary checkout does not skip them.

Regenerate them from this directory. Byte sizes can change with the ffmpeg
build; the tuples below must not.

```bash
cd tests/fixtures/real

ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=64x64:rate=10:duration=0.4" \
  -vf "format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv" \
  -c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p -an -movflags +faststart \
  sdr-bt709.mp4

ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=64x64:rate=10:duration=0.4" \
  -vf "format=yuv420p,setparams=color_primaries=bt2020:color_trc=bt709:colorspace=bt709:range=tv" \
  -c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p -an -movflags +faststart \
  sdr-bt2020-primaries-bt709-transfer.mp4

ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=64x64:rate=10:duration=0.4" \
  -vf "format=yuv420p,setparams=color_primaries=bt2020:color_trc=unknown:colorspace=bt709:range=tv" \
  -c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p -an -movflags +faststart \
  sdr-incomplete-metadata.mp4

ffmpeg -hide_banner -loglevel error -y -f lavfi -i "testsrc2=size=64x64:rate=10:duration=0.4" \
  -vf "format=yuv420p,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv" \
  -c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p -an -movflags +faststart \
  hlg-arib-std-b67.mp4
```

| file | color_space | color_transfer | color_primaries | color_range |
|---|---|---|---|---|
| `sdr-bt709.mp4` | bt709 | bt709 | bt709 | tv |
| `sdr-bt2020-primaries-bt709-transfer.mp4` | bt709 | bt709 | bt2020 | tv |
| `sdr-incomplete-metadata.mp4` | bt709 | unknown | bt2020 | tv |
| `hlg-arib-std-b67.mp4` | bt2020nc | arib-std-b67 | bt2020 | tv |

## Real PQ master (named opt-in)

`master-excerpt-400-416.mp4` is a stream copy (no re-encode) of a real PQ
master, 400–416 s. That source is not committed. The committed synthetic
fixtures do not replace this test. Build the excerpt into a directory and
opt in with:

```bash
HDR_FIXTURES_DIR=/path/to/hdr-fixtures pytest -q tests/test_hdr_color_matrix.py::test_hdr_render_restores_matrix_tag_and_keeps_pixels_identical
```

```bash
mkdir -p "$HDR_FIXTURES_DIR"
ffmpeg -hide_banner -y -ss 400 \
  -i "https://shipstream.risingtidesviral.com/assets/vault/lovenightdrives/intake/61ede3fb73262dc98048e31a4e8a96913ea4717d83809a132ed790d45e950fb1.mp4" \
  -t 16 -map 0:v:0 -c copy \
  "$HDR_FIXTURES_DIR/master-excerpt-400-416.mp4"
```

Expected tuple: `bt2020nc` / `smpte2084` / `bt2020` / `tv`.

`HDR_FIXTURES_DIR` is unset by default. The suite does not read
`~/rt-base-wt/hdr-fixtures` unless that variable points there. A blank value
is unset. When the variable is set:

- Probe-path SDR and HLG checks read the four synthetic names from that
  directory and do not fall back to the committed files. A missing directory,
  a path that is not a directory, or any missing required files fails.
- The PQ master test requires `master-excerpt-400-416.mp4` in that directory.
  A missing required file fails. It skips only when the variable is unset.

The four probe names are `sdr-bt709.mp4`,
`sdr-bt2020-primaries-bt709-transfer.mp4`, `sdr-incomplete-metadata.mp4`,
and `hlg-arib-std-b67.mp4`. Copy the committed synthetic files or generate
them with the lavfi commands above. Re-tagged cuts of the private SDR master
may be placed under the same names. They stay SDR footage with selected tags,
not camera HDR, and they must carry the tuples in the table above:

```bash
SRC=~/source-archive/lovenightwalks/master-2qo-3600-4500.mp4

# plain BT.709 SDR (source bt709 VUI propagates, no setparams needed)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart \
  "$HDR_FIXTURES_DIR/sdr-bt709.mp4"

# bt2020 primaries + bt709 transfer (re-tagged SDR)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=bt2020:color_trc=bt709:colorspace=bt709:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart \
  "$HDR_FIXTURES_DIR/sdr-bt2020-primaries-bt709-transfer.mp4"

# bt2020 primaries + unknown transfer (incomplete metadata, still SDR)
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=bt2020:color_trc=unknown:colorspace=bt709:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart \
  "$HDR_FIXTURES_DIR/sdr-incomplete-metadata.mp4"

# Complete HLG metadata on re-tagged SDR footage: bt2020nc / arib-std-b67 / bt2020 / tv
ffmpeg -hide_banner -loglevel error -y -ss 8 -i "$SRC" -t 1 -map 0:v:0 -an \
  -vf "scale=1080:1920:flags=lanczos,fps=30,format=yuv420p,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv" \
  -c:v libx264 -preset fast -crf 23 -movflags +faststart \
  "$HDR_FIXTURES_DIR/hlg-arib-std-b67.mp4"
```

## Verify a fixture's tags

```bash
ffprobe -v error -select_streams v:0 \
  -show_entries stream=color_space,color_transfer,color_primaries,color_range \
  -of default=noprint_wrappers=1 <file>
```

## Coverage

The partial and mixed clips, and the synthetic SDR and HLG clips, are in the
repo. Those checks need ffmpeg and ffprobe on PATH. The self-contained
`test_synthetic_hdr_signal_preserves_output_tuple_and_pixels` computes PQ/HLG
code values from linear grey levels and encodes them as 10-bit video with
libx264. Complete and missing-primaries tuples must preserve their actual
output fields and decoded pixels. These are synthetic signals, not camera
footage or phone-display validation.

`test_hdr_render_restores_matrix_tag_and_keeps_pixels_identical` is the only
check of the real PQ stream copy. It skips when `HDR_FIXTURES_DIR` is unset
and fails when that directory is missing required files.
