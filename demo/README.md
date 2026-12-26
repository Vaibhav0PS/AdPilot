# AdPilot videos

## Hackathon presentation

Open **HackathonPitch** for the 2 minute 58 second narrated presentation. It runs at 24 fps in 1920 × 1080. The original 48-second cut is available separately under **AdPilot**.

| Start | Section |
| --- | --- |
| 0:00 | Watch the original closing shot and try to recall the offer |
| 0:19 | The problem a small team faces before launch |
| 0:38 | Our solution and the browser technology stack |
| 0:54 | Local video import and hands-on review |
| 1:13 | Frame sampling, MobileNet V2 and scene detection |
| 1:32 | Score weights and timestamped findings |
| 1:51 | Verifying the call to action on screen |
| 2:10 | Original versus extended ending, shown at half speed |
| 2:20 | Review of a separately edited video |
| 2:39 | Proposed customer test, budget and success criteria |

To edit, run `npm ci` and `npm run dev` in this folder. The pitch lives in `src/Pitch.tsx` and shares studio elements with `src/Composition.tsx`. The voiceover and original instrumental in `public/pitch-mix.mp3` were generated with OpenAI Sound and mixed locally. The visual difference chart uses the supplied ad, sampled four times per second. Its highlighted cuts are the positions returned by the app. The side-by-side sequence replays the same edit as the in-app comparison.

The reviewer made the longer version separately by freezing the last frame for 0.75 seconds and then importing the new file. The app previews the change. The scores in both reviews measure visual characteristics. No paid traffic or conversion data was used.

Render the presentation and attach optional English subtitles with FFmpeg.

```sh
npx remotion render HackathonPitch out/AdPilot-Hackathon.mp4 --crf=18 --jpeg-quality=93
ffmpeg -i out/AdPilot-Hackathon.mp4 -i AdPilot-Hackathon.en.srt -map 0:v -map 0:a -map 1:s -c copy -c:s mov_text -metadata:s:s:0 language=eng -disposition:s:0 0 -movflags +faststart AdPilot-Hackathon.mp4
```

Use the [standalone subtitles](AdPilot-Hackathon.en.srt) if the player doesn't support embedded captions. The timed text is also in `captions.en.json`.

## Original short walkthrough

This 48-second composition shows the original Sola ad, a real local upload, MobileNet processing, a timestamped recommendation and an A/B preview. The cursor and file-selection graphic are animated overlays. The comparison is replayed at half speed. The accompanying instrumental was generated with OpenAI Sound.

Use Node.js 22.13+ or 24+. Run `npm ci` here, then `npm run dev` to open Remotion Studio. Edit the named sequences in `src/Composition.tsx`. Run `npm run lint` to check the project and `npx remotion render AdPilot out/AdPilot.mp4` to export a 1920 × 1080 MP4 at 24 fps.

The source video, browser captures and soundtrack are included under `public/`. Inter is distributed with its license. No user uploads are included.
