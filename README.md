# AdPilot

**Would you spend ₹60,000 on the channel with the cheapest orders?** In our simulated launch, Reels brought in 6,200 clicks and 180 orders at ₹100 each. Then 18 orders came back. That puts returns at 10%, above the client’s 8% ceiling.

## The campaign agent

Open **Agent**, pick a client request and press **Run agent**. The agent retrieves only the reports published by the cutoff, reads the client's rules, watches each creative, gates every placement, splits the budget, designs the next test and checks every number in its write-up. Money it cannot justify stays unspent. Amazon Nova 2 Lite on Amazon Bedrock reads and looks; Python decides. The three brands and all reports are fictional.

It was first built for HackerRank Orchestrate. Here it runs on new demo data with a live interface.

```sh
pip install -r agent/requirements.txt
npm ci && npm run build
aws sso login --profile dev-aws   # any profile with Bedrock access in ap-south-1, named dev-aws
python agent/server.py            # http://127.0.0.1:8787
```

The server listens on localhost only and caps each run at $0.20 of model spend. **Run without the model** shows the deterministic path with no AWS account.

## Why advertising teams face this decision

The next media buy can come due while the results of the last one are still changing. A customer can buy days after clicking an ad, and a returned order can change the value of a reported sale. Google Ads documents both [conversion delays](https://support.google.com/google-ads/answer/6239119?hl=en) and [adjustments for returns](https://support.google.com/google-ads/answer/7686447?hl=en).

Meanwhile the editor needs to decide which shot to change. An order report can flag a problem, but it cannot show how long the offer stayed on screen. A video timeline can answer that question, but it cannot tell the team whether a new test fits the budget and reporting deadline.

AdPilot reviews the video in the browser, points to an exact moment and proposes a controlled test. Its campaign planner checks the evidence available on the decision date, allocates the remaining budget and explains what it held back. Change the brief to see the decision change.

**[Watch Launch Day · 2:56 · 3K at 60 fps](https://github.com/Vaibhav0PS/AdPilot/raw/refs/heads/main/demo/AdPilot-LaunchDay.mp4)** · [English subtitles](demo/LaunchDay.en.srt) · [Chapters and source](demo/README.md)

![AdPilot showing the Sola ad, scene timeline and timestamped findings](demo/public/studio60.png)

**In the Sola sample**, the shop button appears with just 1.25 seconds left. This suggests an edit worth testing. The analysis cannot establish why orders came back. Open **A/B test plan → Compare endings** to preview the original beside a two-second hold. The preview changes playback only. It leaves your video untouched.

We made a second file with that extra 0.75 seconds and ran it through AdPilot. The pacing score rose from 71 to 96, and both reviews detected five shots. This is a check on the editing rule. We would need a campaign test to measure whether the change affects completion rates and cost per order.

## Change the decision

Open **Campaign** or **Plan campaign budget**. The proposed edit comes from the active clip. Every clip uses the same four fictional delivery reports for this simulation. Uploading a video never creates real marketing data.

![Campaign planner with the original budget and return limit](demo/public/budget60.png)

| Try these settings | What the agent decides |
| --- | --- |
| ₹1,00,000 budget, 8% limit, 18 Dec | Reels has 6,200 clicks, but 18 of 180 orders came back. Its 10% return rate disqualifies it. Shorts gets ₹45,000 and Stories gets ₹30,000. The test gets ₹22,000 and ₹3,000 stays unspent. |
| Lower the budget to ₹85,000 | After media, ₹10,000 remains. It cannot cover two ₹10,000 groups plus setup, so the test stays unfunded. |
| Keep ₹85,000 and raise the limit to 10% | Reels qualifies at exactly 10%. It costs ₹100 per order and takes ₹60,000. The other ₹25,000 goes to Shorts. |
| Reset, then move the decision date to 20 Dec | Report IN-44 becomes available. The new pooled cost puts Stories first. Four live days plus two reporting days would put results on 26 Dec, past the deadline. |

**View reports** shows the source IDs, dates and exclusions. **Export plan** saves a JSON snapshot with the brief, evidence, test, allocations and balance. The planner pools spend and returns across completed, eligible records, then divides both by total orders. It fills media caps in ascending order of historical cost per order. The A/B test uses separate inventory and requires enough money and time for both groups.

The planner runs locally against the sample scenario. It never buys ads or connects to a live account. Historical costs guide the ranking and do not guarantee future results.

## How we built it

| Component | Role |
| --- | --- |
| JavaScript, CSS and Vite | Video workspace, timeline, reports and static build |
| HTML video and Canvas | Seek through the selected clip and extract frames locally |
| TensorFlow.js and MobileNet V2 | Compare visual features between frames |
| JavaScript decision rules | Detect cuts, score the edit, prioritize a finding and suggest a test |
| [Allocation policy](src/allocate.js) | Apply the reporting cutoff, check eligibility and return limits, rank channels, and check test cost and timing |
| [Remotion](demo/README.md) | Animate the pitch from browser captures and original product footage |

## Try it

Use Node 22.13+ or 24+. Run `npm ci` and `npm run dev`, then open the address Vite prints. For a static deployment, run `npm run build` and serve `dist/` with byte-range support. Run `npm test` to check the review policy and campaign logic, including budget conservation across all 1,470 combinations of the controls.

1. Open **Library** and choose **Play all**, then **Analyze all**. Compare three original ads or drag in a video of your own. Use an H.264 MP4 for the broadest browser compatibility.
2. Scrub the filmstrip or click any insight to inspect that moment. Space toggles playback and the arrow keys move a second.
3. Open **A/B test plan** for a proposed edit and measurement plan. **Export report** saves a text brief. Library entries last until refresh.

![Three ads reviewed in the creative library](demo/public/library-three.png)

| Ad | Finding in our browser run | Edit to test |
| --- | --- | --- |
| Sola · Citrus Rush | Five shots with 1.25 seconds for the closing offer | Hold the final card for two seconds |
| Orbit · No. 01 | Three shots with a dark opening | Open on a better-lit view of the watch |
| Luma · Rose Dew | A single 7.5-second shot | Cut to a product detail halfway through |

All three product animations are original and use excerpts of an instrumental generated with OpenAI Sound. No account, cloud uploads or advertising spend are required.

## Local vision engine

The browser samples the timeline, compares frames and uses MobileNet V2 embeddings to distinguish changes of subject from simple motion. A decision policy turns these measurements into editing and split-test suggestions. Visual checks are heuristics, never a prediction of reach or sales.

The local score weights opening motion and brightness at 40%, contrast at 30%, and pacing at 30%. The agent selects the first issue in timeline order for a controlled test. When it picks a short ending, it builds a synchronized preview. Cuts are estimates from up to 60 frames, so long clips and quick transitions can be missed. If the model fails to load, the review labels itself as motion-only. The model does not read text or evaluate audio.

The bundled [Google MobileNet V2 0.50/224 model](https://tfhub.dev/google/imagenet/mobilenet_v2_050_224/classification/2) uses the [Apache 2.0 license](public/model/LICENSE.txt). Its weights ship with the app so the footage stays local.

## Background

This project grew out of our HackerRank Orchestrate campaign allocation work. For Cosmicraft, we built the browser video studio and reimplemented a subset of the allocation logic with independent sample reports.
