# AdPilot

**[Download the hackathon film · 1:47 · 3K at 60 fps](https://github.com/Vaibhav0PS/AdPilot/raw/refs/heads/main/demo/AdPilot-Iceberg.mp4)** · [English subtitles](demo/AdPilot-Iceberg.srt) · [Chapters and cost breakdown](demo/README.md)

**The cheapest ad in Delhi gets $0, because the agent watched it.** It costs $4 per order, the best of all five deliveries. The client's rule says the soda can must appear in the first second. This cut shows two full seconds of orange slice first.

### [Try the live demo](https://tln2mbuvy4aysejn4yg25uzkai0ulhbr.lambda-url.ap-south-1.on.aws/)

Press **See how it works** for the 1:47 film. Or pick a client, guess which ad you would fund, then press **Let the agent decide**. No account needed. The three brands and every report are fictional.

![The agent's evidence: frames it checked and the ad it refused](docs/agent.png)

## What the agent does

Marketing teams have to fund the next round while results are still arriving. AdPilot decides where the next dollar goes and shows why:

1. **Retrieves** only the reports published by the evidence cutoff.
2. **Reads** the client's request and rules, and quotes the sentence behind each rule.
3. **Measures** cost per outcome and the client's limit (returns, cancellations, rejections).
4. **Watches** each video creative and checks the client's creative rule on real frames.
5. **Allocates** the budget in exact cents and holds back what it cannot justify.
6. **Designs** the next A/B test and prices it against the money left.
7. **Fact-checks** every number in its write-up against the sources.

Amazon Nova 2 Lite on Amazon Bedrock does the reading and looking. Python makes every decision, and it rejects quotes or figures from the model that do not appear in the source.

| Campaign | Funded / held back | What it refuses |
| --- | --- | --- |
| Sola, soda launch | $1,250 / $250 | The orange-slice cut (no can in the first second) and one ad over the 8% return limit |
| Orbit, watch pre-orders | $700 / $500 | Singapore, still pending, and a text ad over the 5% cancellation limit |
| Luma, serum samples | $500 / $400 | A text ad that cannot show the bottle, and Denver over the 10% rejection limit |

Change the budget, the limit or the cutoff date and the plan changes with it. **Video review** scores any video you drop in, entirely in your browser. Press **Have the AI watch this video** and 12 still frames go to Amazon Nova, which says what the ad shows, when the product first appears and what to fix before spending. Nothing is sent until you press it.

## Architecture

```text
Browser ── Lambda function URL (streaming) ── one container on AWS Lambda
                                               ├─ web app (Vite, plain JavaScript)
                                               ├─ agent (Python): retrieval, rules, metrics, solver, tests
                                               ├─ Amazon Bedrock · Nova 2 Lite (text and vision)
                                               └─ DynamoDB · daily model-call counter
```

| Part | Where |
| --- | --- |
| Agent | [`agent/`](agent), with an independent [evaluator](agent/evaluation) that re-derives each decision |
| Agent screen | [`src/agent.js`](src/agent.js) |
| Video review (MobileNet V2 in the browser) | [`src/review.js`](src/review.js), [`src/analyze.js`](src/analyze.js) |
| AI review of an uploaded video | [`src/aiReview.js`](src/aiReview.js), [`agent/video_review.py`](agent/video_review.py) |
| Demo data builder | [`scripts/demo_data.py`](scripts/demo_data.py) |
| Lambda container and CloudFormation | [`deploy/`](deploy) |

The public demo takes no free text. It accepts only the built-in requests, their controls and up to 12 small video frames for review, caps each run at $0.20 of model spend and caps model calls per day. Answers from identical earlier runs are reused at no cost.

## Run it locally

Python 3.13, Node 22.13+ or 24+.

```sh
pip install -r agent/requirements.txt
npm ci && npm run build
python scripts/demo_data.py
aws sso login --profile dev-aws   # a profile named dev-aws with Bedrock access in ap-south-1
python agent/server.py            # http://127.0.0.1:8787
```

**Run without the model** works with no AWS account and shows what the rules alone can decide. `npm test` checks the video review.

## Deploy

Needs Docker and the AWS CLI. The script builds the container, pushes it to Amazon ECR and deploys [`deploy/template.yaml`](deploy/template.yaml).

```powershell
./deploy/deploy.ps1
```

## Background

The agent was first built for HackerRank Orchestrate. For this hackathon it got an original demo dataset, a live interface and an AWS deployment.

The bundled [Google MobileNet V2 0.50/224 model](https://tfhub.dev/google/imagenet/mobilenet_v2_050_224/classification/2) uses the [Apache 2.0 license](public/model/LICENSE.txt).
