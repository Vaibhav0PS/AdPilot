# AdPilot

A video creative review studio. Pick a clip and inspect the moments worth testing before paying for an ad placement.

## Try it

Use Node 22.13+ or 24+. Run `npm ci` and `npm run dev`, then open the address Vite prints. For a static deployment, run `npm run build` and serve `dist/` with byte-range support. Run `npm test` for the review policy tests.

1. Play the original 12-second **Sola** spot or drag a video onto the page. Use an H.264 MP4 for the broadest browser compatibility.
2. Scrub the filmstrip or click any insight to inspect that moment. Space toggles playback and the arrow keys move a second.
3. Open **A/B test plan** for a proposed edit and measurement plan. **Export report** saves a text brief. Library entries last until refresh.

The sample is an original procedural product animation with an instrumental generated using OpenAI Sound. No account, cloud uploads or advertising spend are required.

## Local vision engine

The browser samples the timeline, compares frames and uses MobileNet V2 embeddings to distinguish changes of subject from simple motion. A decision policy turns these measurements into editing and split-test suggestions. Visual checks are heuristics, never a prediction of reach or sales.

The bundled [Google MobileNet V2 0.50/224 model](https://tfhub.dev/google/imagenet/mobilenet_v2_050_224/classification/2) uses the [Apache 2.0 license](public/model/LICENSE.txt). Its weights ship with the app so the footage stays local.

## Background

This project grew out of our earlier HackerRank Orchestrate campaign allocation work. The browser video studio and its review engine were built separately for Cosmicraft.
