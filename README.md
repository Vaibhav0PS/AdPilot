# AdPilot

A video creative review studio. Pick a clip and inspect the moments worth testing before paying for an ad placement.

## Local vision engine

The browser samples the timeline, compares frames and uses MobileNet V2 embeddings to distinguish changes of subject from simple motion. A decision policy turns these measurements into editing and split-test suggestions. Visual checks are heuristics, never a prediction of reach or sales.

The bundled [Google MobileNet V2 0.50/224 model](https://tfhub.dev/google/imagenet/mobilenet_v2_050_224/classification/2) uses the [Apache 2.0 license](public/model/LICENSE.txt). Its weights ship with the app so the footage stays local.

## Background

This project grew out of our earlier HackerRank Orchestrate campaign allocation work. The browser video studio and its review engine were built separately for Cosmicraft.
