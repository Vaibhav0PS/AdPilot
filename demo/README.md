# AdPilot walkthrough

This 48-second composition shows the original Sola ad, a real local upload, MobileNet processing, a timestamped recommendation and an A/B preview. The cursor and file-selection graphic are animated overlays. The comparison is replayed at half speed. The accompanying instrumental was generated with OpenAI Sound.

Use Node.js 22.13+ or 24+. Run `npm ci` here, then `npm run dev` to open Remotion Studio. Edit the named sequences in `src/Composition.tsx`. Run `npm run lint` to check the project and `npx remotion render AdPilot out/AdPilot.mp4` to export a 1920 × 1080 MP4 at 24 fps.

The source video, browser captures and soundtrack are included under `public/`. Inter is distributed with its license. No user uploads are included.
