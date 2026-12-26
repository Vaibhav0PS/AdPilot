# AdPilot videos

## Launch Day · Hackathon presentation

[Watch the captioned film](https://github.com/Vaibhav0PS/AdPilot/raw/refs/heads/main/demo/AdPilot-LaunchDay.mp4) · [English subtitle file](LaunchDay.en.srt)

The film opens with a media buy that looks promising until the returns report arrives. The campaign amounts, brands and five-day reporting example are fictional. The underlying reporting issues are described in Google Ads Help on [delayed conversions](https://support.google.com/google-ads/answer/6239119?hl=en) and [adjusting returned orders](https://support.google.com/google-ads/answer/7686447?hl=en).

| Start | What the judges see |
| --- | --- |
| 0:00 | The ₹60,000 media buy and a late surprise |
| 0:16 | Eighteen returns out of 180 orders, against an 8% limit |
| 0:23 | Why the next budget can be due before sales and refunds are known |
| 0:32 | The editor's question and how AdPilot connects it to the budget |
| 0:49 | Orbit, Luma and Sola play together, followed by three distinct findings |
| 1:01 | The library results and local video review |
| 1:10 | JavaScript, Vite, Canvas, TensorFlow.js and MobileNet V2 |
| 1:34 | Inspecting the original offer, then comparing two endings |
| 2:01 | The reporting cutoff and the return limit that rules out Reels |
| 2:30 | Pricing a test, then changing the budget and the return limit |

Open **LaunchDay** in Remotion Studio. The final video has 10,543 frames at 2880 × 1620 and 60 fps. The studio version shares scenes with `Presentation.tsx`. The export uses rendered Remotion scenes, selections from the previous 3K cut, a three-ad montage and FFmpeg for the final edit. The English captions are always visible. The sidecar SRT is for reuse in editing. Narration and the instrumental were generated with OpenAI Sound and mixed locally.

```sh
npm ci
npm run dev
npx remotion render LaunchDay out/LaunchDay.mp4 --crf=21 --jpeg-quality=95 --x264-preset=veryfast
```

## Earlier single-ad presentation · 3K at 60 fps

[Watch the 3K MP4](https://github.com/Vaibhav0PS/AdPilot/raw/refs/heads/main/demo/AdPilot-3K60.mp4) or open **AdPilot3K** in Remotion Studio. The 2:42 presentation has 9,720 frames at 2880 × 1620. The footage, browser captures, faster narration, music and English captions are included in this directory.

| Start | Section |
| --- | --- |
| 0:00 | Why a campaign with ₹1 lakh left should look beyond clicks |
| 0:13 | Upload the Sola video and review it locally |
| 0:25 | JavaScript, Vite, Canvas, TensorFlow.js and the decision rules |
| 0:34 | Sample 48 frames and detect five shots |
| 0:48 | Inspect the offer at 10.75 seconds |
| 1:11 | Compare both endings in real time |
| 1:19 | Recheck the revised cut and design a controlled test |
| 1:47 | Open the campaign planner and exclude a late report |
| 2:01 | Apply the return ceiling and price the experiment |
| 2:24 | Lower the budget, change the limit and export the new decision |

Run `npm ci` and `npm run dev` in this directory. Edit `src/Presentation.tsx` and check the project with `npm run lint`. The earlier cuts remain editable as **HackathonPitch** and **AdPilot**.

```sh
npx remotion render AdPilot3K out/AdPilot3K.mp4 --crf=20 --jpeg-quality=95 --x264-preset=veryfast
ffmpeg -i out/AdPilot3K.mp4 -i AdPilot-3K.en.srt -map 0:v -map 0:a -map 1:s -c copy -c:s mov_text -metadata:s:s:0 language=eng -disposition:s:0 0 -movflags +faststart out/AdPilot-3K60.mp4
```

The animation uses high-resolution captures from the working browser app. The pointer, drag gesture, framing and callouts are animated. The campaign values are calculated by the planner from fictional reports. The product animation was rendered separately at 3K and 60 fps for this cut. The app uses a lighter 720p source file for analysis. The voiceover and original music were generated with OpenAI Sound and edited locally. [English subtitles](AdPilot-3K.en.srt) are available separately.

## Earlier video review draft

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
