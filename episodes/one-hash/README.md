# One hash, two networks

![Opening chapter with two linked wireframe rings representing the parent and child networks](preview.jpg)

An interactive field study on Bitcoin-compatible merge-mining. Open [the presentation](index.html) locally or through the studio dashboard. The source links are accessible from every chapter. The presentation and its artwork run offline.

- Use the chapter strip, left and right arrow keys, or keys 1 through 4.
- In the commitment chapter, select a stage to trace the two Merkle branches.
- In the target lab, move the candidate hash across both thresholds. Exactly 24 passes both illustrative targets. Exactly 112 passes only the Syscoin target.
- In the final chapter, select the observation that establishes Bitcoin inclusion.

## Vertical cut

[Watch the 48-second MP4](one-hash.mp4). The file is a silent 720 × 1280 H.264 cut with on-screen explanations at 24 fps.

To render another copy, install Node.js 22 or later, Chrome or Chromium, and FFmpeg with its libx264 encoder. From this directory run the following command with a fresh output filename.

```sh
node render.mjs ./one-hash-new.mp4
```

Set `CHROME_PATH` and `FFMPEG_PATH` to select custom executable locations. Chromium on Linux should be available as `chromium`. The renderer uses a temporary browser profile and deterministic frame timing. An existing output file is preserved.

An alternative renderer can open `index.html?capture=1` at 720 × 1280. Call `window.episode.seek(seconds)` before each frame. The cut changes to the commitment path at 7 seconds, the target lab at 23 seconds, and the evidence question at 36 seconds. Its closing answer appears at 40 seconds.

## Evidence

The numerical values and chain diagrams illustrate the mechanism. They do not represent a specific block or historical Bitcoin inclusion. Review actual work and commitment checks in [Syscoin Core v5.1.3](https://github.com/syscoin/syscoin/blob/v5.1.3/src/validation.cpp#L1870-L1879) and [the AuxPoW verifier](https://github.com/syscoin/syscoin/blob/v5.1.3/src/auxpow.cpp#L39-L113). The active-chain evidence test is described in [Syscoin’s Core architecture guide](https://docs.syscoin.org/docs/architecture/core).
