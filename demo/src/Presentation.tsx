import {
  AbsoluteFill,
  CanvasImage,
  Easing,
  Sequence,
  staticFile,
  Track,
  useCurrentFrame,
  interpolate,
} from "remotion";
import { Audio, Video } from "@remotion/media";
import { Mark, Pointer } from "./Composition";
import { Beat, Experiment, Features, Graph, Result } from "./Pitch";

const acid = "#cefb68",
  ink = "#101111",
  quiet = "#bbc0bd",
  amber = "#ffb676",
  azure = "#96bcff";
const ease = {
  easing: Easing.bezier(0.24, 0.78, 0.18, 1),
  extrapolateLeft: "clamp",
  extrapolateRight: "clamp",
} as const;
const move = (f: number, a: number, b: number, start = 0, end = 1) =>
  interpolate(f, [a, b], [start, end], ease);
const Spot = ({ from = 0 }: { from?: number }) => (
  <Video
    name="Sola / 3K product animation"
    muted
    trimBefore={from}
    src={staticFile("sola3k.mp4")}
    objectFit="cover"
    style={{ width: "100%", height: "100%" }}
  />
);
const Label = ({ children }: { children: string }) => (
  <div
    style={{
      color: acid,
      fontWeight: 600,
      letterSpacing: 4,
      fontSize: 25,
      textTransform: "uppercase",
    }}
  >
    {children}
  </div>
);
const Identity = () => (
  <div
    style={{
      display: "flex",
      alignItems: "center",
      gap: 17,
      letterSpacing: "-.06em",
      fontWeight: 675,
      fontSize: 76,
    }}
  >
    <Mark />
    AdPilot
  </div>
);
const Intro = ({ outro = false }: { outro?: boolean }) => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill>
      <div
        style={{
          position: "absolute",
          left: 926,
          top: 0,
          width: 994,
          height: 1080,
          overflow: "hidden",
        }}
      >
        {outro ? (
          <>
            <Sequence durationInFrames={143}>
              <Spot from={37} />
            </Sequence>
            <Sequence from={143}>
              <Spot from={420} />
            </Sequence>
          </>
        ) : (
          <Spot />
        )}
      </div>
      <div
        style={{
          position: "absolute",
          left: 106,
          top: 110,
          width: 780,
          translate: "0 " + move(f, 0, 45, 45, 0) + "px",
        }}
      >
        <Identity />
        <div
          style={{
            fontSize: outro ? 115 : 137,
            letterSpacing: "-.07em",
            fontWeight: 670,
            color: acid,
            lineHeight: 1,
            marginTop: 148,
            whiteSpace: "pre-line",
          }}
        >
          {outro ? "Every rupee\naccounted\nfor." : "₹1,00,000"}
        </div>
        <div
          style={{
            fontSize: outro ? 36 : 65,
            letterSpacing: "-.04em",
            lineHeight: 1.15,
            marginTop: 38,
            width: 705,
          }}
        >
          {outro
            ? "github.com/Vaibhav0PS/AdPilot"
            : "Where should your ad budget go?"}
        </div>
      </div>
      <div
        style={{
          position: "absolute",
          left: 110,
          bottom: 99,
          fontSize: 26,
          letterSpacing: 3,
          color: quiet,
        }}
      >
        AI AGENT HACKATHON 2026
      </div>
    </AbsoluteFill>
  );
};
const Conflict = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "100px 112px" }}>
      <Label>01 / The problem</Label>
      <div
        style={{
          fontSize: 100,
          fontWeight: 650,
          letterSpacing: "-.055em",
          marginTop: 35,
        }}
      >
        One ad leads on two counts.
      </div>
      <div style={{ display: "flex", gap: 95, marginTop: 90 }}>
        {["Clicks", "Returned orders"].map((label, j) => (
          <div key={label} style={{ width: 785 }}>
            <div style={{ fontSize: 39, marginBottom: 46, color: quiet }}>
              {label}
            </div>
            {["Reels", "Shorts", "Stories"].map((name, i) => (
              <div key={name} style={{ marginBottom: 34 }}>
                <div
                  style={{
                    fontSize: 41,
                    display: "flex",
                    justifyContent: "space-between",
                    marginBottom: 18,
                  }}
                >
                  {name}
                  <b style={{ color: i === 0 ? (j ? amber : acid) : "white" }}>
                    {(j ? [18, 8, 9] : [6200, 3800, 3100])[i].toLocaleString(
                      "en-US",
                    )}
                  </b>
                </div>
                <div
                  style={{ height: 18, background: "#292b2a", borderRadius: 6 }}
                >
                  <div
                    style={{
                      background: i === 0 ? (j ? amber : acid) : "#8c9691",
                      width:
                        move(
                          f,
                          j * 45 + i * 6,
                          j * 45 + i * 6 + 48,
                          0,
                          (j ? [100, 44.44, 50] : [100, 61.3, 50])[i],
                        ) + "%",
                      height: 18,
                      borderRadius: 6,
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
      <div
        style={{
          position: "absolute",
          bottom: 110,
          left: 112,
          color: acid,
          fontSize: 48,
          letterSpacing: "-.04em",
          opacity: move(f, 150, 177),
        }}
      >
        Would you still fund Reels?
      </div>
      <div
        style={{
          position: "absolute",
          right: 109,
          bottom: 118,
          fontSize: 29,
          color: quiet,
        }}
      >
        Sola / Simulated campaign
      </div>
    </AbsoluteFill>
  );
};
type View = [number, number, number]; // Centre x, centre y, visible width in the 1440 × 900 capture.
type Aim = [number, number, number, number, number];
const wide: View = [720, 450, 1440];
const shot = (file: string) => (
  <CanvasImage
    name="Studio capture"
    src={staticFile(file + ".png")}
    style={{ position: "absolute", left: 0, top: 0, width: 1440, height: 900 }}
  />
);
const Desk = ({
  section,
  title,
  note,
  file,
  at = wide,
  to,
  aim,
  focus,
  play = false,
  overlay,
  drag,
}: {
  section: string;
  title: string;
  note: string;
  file: string;
  at?: View;
  to?: View;
  aim?: Aim;
  focus?: [number, number, number, number];
  play?: boolean;
  overlay?: React.ReactNode;
  drag?: "budget" | "limit";
}) => {
  const f = useCurrentFrame();
  const p = move(f, 10, 109);
  const [cx, cy, width] = at.map((v, i) => v + ((to ?? at)[i] - v) * p);
  const z = 1260 / width;
  const phase = move(f, 56, 118);
  const direction = drag === "budget" ? -47 : 69;
  const snapshots =
    drag === "budget"
      ? ["budget60", "b95", "b90", "hold60"]
      : ["hold60", "r09", "change60"];
  const still = drag
    ? snapshots[Math.round(phase * (snapshots.length - 1))]
    : file;
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", width: 527, left: 78, top: 139 }}>
        <Label>{section}</Label>
        <div
          style={{
            whiteSpace: "pre-line",
            fontSize: 91,
            letterSpacing: "-.06em",
            lineHeight: 1.04,
            fontWeight: 660,
            marginTop: 91,
            translate: "0 " + move(f, 0, 35, 36, 0) + "px",
          }}
        >
          {title}
        </div>
        <div
          style={{
            width: 462,
            color: quiet,
            fontSize: 36,
            lineHeight: 1.36,
            marginTop: 44,
            letterSpacing: "-.025em",
            opacity: move(f, 8, 35),
          }}
        >
          {note}
        </div>
      </div>
      <div
        style={{
          position: "absolute",
          left: 600,
          top: 146,
          width: 1260,
          height: 788,
          overflow: "hidden",
          borderRadius: 21,
          outline: "2px solid #383a39",
          background: ink,
          translate: "0 " + move(f, 0, 30, 14, 0) + "px",
        }}
      >
        <div
          style={{
            position: "absolute",
            left: 630 - cx * z,
            top: 394 - cy * z,
            width: 1440,
            height: 900,
            transformOrigin: "top left",
            transform: "scale(" + z + ")",
          }}
        >
          {shot(still)}
          {play && (
            <div
              style={{
                position: "absolute",
                left: 65,
                top: 197,
                width: 846,
                height: 477,
                overflow: "hidden",
                borderRadius: 16,
              }}
            >
              <Spot from={120} />
            </div>
          )}
          {focus && (
            <div
              style={{
                position: "absolute",
                top: focus[1],
                left: focus[0],
                width: focus[2],
                height: focus[3],
                border: 3 / z + "px solid " + acid,
                borderRadius: 9,
                opacity: move(f, 34, 55),
              }}
            />
          )}
          {overlay}
          {aim && (
            <Sequence layout="none" from={aim[0]}>
              <Pointer x={aim[1]} y={aim[2]} fromX={aim[3]} fromY={aim[4]} />
            </Sequence>
          )}
          {drag && (
            <div
              style={{
                position: "absolute",
                left: 0,
                top: 0,
                translate: direction * phase + "px 0px",
              }}
            >
              <Pointer
                x={drag === "budget" ? 258 : 275}
                y={drag === "budget" ? 418 : 495}
                fromX={400}
                fromY={590}
              />
            </div>
          )}
        </div>
      </div>
    </AbsoluteFill>
  );
};
const Pick = () => {
  const f = useCurrentFrame();
  return (
    <Desk
      file="pick60"
      section="02  /  Import"
      title={"Select\nthe spot."}
      note="Sola — Citrus Rush.mp4"
      overlay={
        <div
          style={{
            position: "absolute",
            left: move(f, 0, 75, 250, 690),
            top: move(f, 0, 75, 670, 380),
            background: "#262928",
            borderRadius: 18,
            padding: 15,
            display: "flex",
            alignItems: "center",
            gap: 20,
            fontSize: 28,
            boxShadow: "0 20px 70px #0007",
            border: "2px solid " + acid,
          }}
        >
          <CanvasImage
            src={staticFile("last.jpg")}
            style={{ width: 174, height: 98, borderRadius: 9 }}
          />
          <div style={{ paddingRight: 20 }}>
            Sola — Citrus Rush.mp4
            <div style={{ color: quiet, fontSize: 21, marginTop: 7 }}>
              00:12 · Drop to review
            </div>
          </div>
        </div>
      }
    />
  );
};
const Build = () => {
  const f = useCurrentFrame();
  const entries = [
    ["JavaScript + Vite", "Run the studio"],
    ["Canvas", "Sample the footage"],
    ["TensorFlow.js", "Extract MobileNet V2 features"],
    ["Decision rules", "Pick an edit and allocate spend"],
  ];
  return (
    <AbsoluteFill style={{ padding: "99px 112px" }}>
      <Label>03 / How we built it</Label>
      <div
        style={{
          fontSize: 93,
          letterSpacing: "-.055em",
          fontWeight: 655,
          marginTop: 34,
        }}
      >
        From raw frames to a decision.
      </div>
      <div style={{ marginTop: 75 }}>
        {entries.map(([name, job], i) => {
          const enter = move(f, [0, 125, 252, 390][i], [36, 161, 288, 426][i]);
          return (
            <div
              key={job}
              style={{
                display: "flex",
                height: 144,
                borderTop: "2px solid #363937",
                alignItems: "center",
                opacity: 0.26 + 0.74 * enter,
                translate:
                  move(
                    f,
                    [0, 125, 252, 390][i],
                    [36, 161, 288, 426][i],
                    34,
                    0,
                  ) + "px 0",
              }}
            >
              <div style={{ fontSize: 30, color: acid, width: 119 }}>
                0{i + 1}
              </div>
              <div
                style={{
                  fontSize: 60,
                  width: 645,
                  fontWeight: 600,
                  letterSpacing: "-.04em",
                }}
              >
                {name}
              </div>
              <div
                style={{ fontSize: 43, color: quiet, letterSpacing: "-.025em" }}
              >
                {job}
              </div>
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
const Comparison = () => {
  const f = useCurrentFrame();
  const time = (f - 203) / 60;
  return (
    <AbsoluteFill style={{ padding: "97px 109px" }}>
      <Label>06 / Preview the test</Label>
      <div
        style={{
          fontSize: 89,
          fontWeight: 655,
          letterSpacing: "-.055em",
          marginTop: 28,
        }}
      >
        How long can you see the offer?
      </div>
      <div style={{ display: "flex", gap: 38, marginTop: 77 }}>
        {[1.25, 2].map((seconds, i) => (
          <div key={i} style={{ width: 832 }}>
            <div
              style={{
                fontSize: 38,
                marginBottom: 26,
                color: i ? acid : "white",
              }}
            >
              {i ? "B   /   Extended · 2.00s" : "A   /   Original · 1.25s"}
            </div>
            <div
              style={{
                width: 832,
                height: 468,
                position: "relative",
                overflow: "hidden",
                borderRadius: 12,
                background: "#232624",
              }}
            >
              <Sequence durationInFrames={278}>
                <Spot from={442} />
              </Sequence>
              {i === 1 && (
                <Sequence from={278} durationInFrames={45}>
                  <CanvasImage
                    src={staticFile("last.jpg")}
                    style={{ width: 832, height: 468 }}
                  />
                </Sequence>
              )}
              {time >= seconds && f < 384 && (
                <AbsoluteFill
                  style={{
                    justifyContent: "center",
                    alignItems: "center",
                    fontSize: 46,
                    color: quiet,
                  }}
                >
                  End of spot
                </AbsoluteFill>
              )}
              {f >= 384 && (
                <AbsoluteFill>
                  <CanvasImage
                    src={staticFile("last.jpg")}
                    style={{ width: 832, height: 468, opacity: i ? 1 : 0.55 }}
                  />
                </AbsoluteFill>
              )}
            </div>
            <div style={{ height: 9, marginTop: 20, background: "#363735" }}>
              <div
                style={{
                  width: 100 * Math.min(1, Math.max(0, time / seconds)) + "%",
                  height: 9,
                  background: i ? acid : "white",
                }}
              />
            </div>
          </div>
        ))}
      </div>
      <div style={{ fontSize: 34, color: quiet, marginTop: 47 }}>
        {f < 203
          ? "Both videos play at normal speed."
          : f < 384
            ? "Timing the closing shot…"
            : "Version B holds the final frame for another 0.75 seconds."}
      </div>
    </AbsoluteFill>
  );
};
const Split = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "110px 112px" }}>
      <Label>10 / Allocate</Label>
      <div
        style={{
          fontSize: 96,
          fontWeight: 645,
          marginTop: 39,
          letterSpacing: "-.057em",
        }}
      >
        Two channels reach their caps.
      </div>
      <div
        style={{
          display: "flex",
          gap: 5,
          marginTop: 91,
          height: 160,
          background: "#262927",
          borderRadius: 15,
          overflow: "hidden",
        }}
      >
        {[
          [45, acid],
          [30, azure],
          [25, "#535953"],
        ].map(([w, c], i) => (
          <div
            key={c}
            style={{
              width: move(f, i * 44, i * 44 + 56, 0, Number(w)) + "%",
              background: c,
            }}
          />
        ))}
      </div>
      <div style={{ display: "flex", gap: 41, marginTop: 72 }}>
        {["Shorts", "Stories", "Remaining"].map((name, i) => (
          <div
            key={name}
            style={{ width: 526, opacity: move(f, i * 44, i * 44 + 32) }}
          >
            <div style={{ fontSize: 40, color: quiet }}>{name}</div>
            <div
              style={{
                fontSize: 99,
                letterSpacing: "-.06em",
                marginTop: 15,
                fontWeight: 620,
                color: [acid, azure, "white"][i],
              }}
            >
              {["₹45,000", "₹30,000", "₹25,000"][i]}
            </div>
          </div>
        ))}
      </div>
      <div
        style={{
          color: quiet,
          marginTop: 105,
          fontSize: 40,
          opacity: move(f, 128, 158),
        }}
      >
        Is there enough left for the longer ending test?
      </div>
    </AbsoluteFill>
  );
};

// All cue points are native 60 fps frame numbers, aligned with the mixed narration.
export const cuts: [number, string, React.ReactNode][] = [
  [0, "The brief", <Intro />],
  [220, "A deceptive click leader", <Conflict />],
  [
    489,
    "Our solution",
    <Desk
      file="budget60"
      section="01  /  Our solution"
      title={"AdPilot"}
      note="Review the footage. Check campaign history. Allocate the budget."
      to={[720, 470, 1330]}
    />,
  ],
  [808, "Sola product film", <Spot />],
  [1034, "Select the video", <Pick />],
  [
    1140,
    "Local playback",
    <Desk
      section="02  /  Studio"
      title={"Local\nreview."}
      note="The video stays on your device."
      file="studio60"
      to={[490, 447, 930]}
      play
    />,
  ],
  [1497, "Our stack", <Build />],
  [2014, "Sampling and embeddings", <Features />],
  [2477, "Detect cuts", <Graph />],
  [
    2897,
    "Creative review",
    <Desk
      section="05  /  Review"
      file="studio60"
      title={"73 / 100"}
      note="An editing score measures visual cues. Sales need a separate test."
      to={[1152, 341, 517]}
    />,
  ],
  [
    3110,
    "Follow the evidence",
    <Desk
      section="05  /  Inspect"
      file="studio60"
      title={"Check the\nlast shot."}
      note="Click the timestamp to verify the finding."
      at={[1120, 621, 635]}
      to={[1155, 704, 492]}
      aim={[137, 1312, 704, 1044, 620]}
    />,
  ],
  [
    3321,
    "Jump to 10.75s",
    <Desk
      section="05  /  Inspect"
      file="offer60"
      title={"10.75s"}
      note="The last shot starts here."
      to={[490, 437, 910]}
    />,
  ],
  [
    3546,
    "Read the offer",
    <Desk
      section="05  /  Verify"
      file="offer60"
      title={"1.25s to\nread it."}
      note="The invitation to shop is only visible in the final shot."
      at={[490, 437, 901]}
      to={[310, 505, 480]}
      focus={[135, 535, 161, 58]}
    />,
  ],
  [
    3772,
    "Human review",
    <Desk
      section="05  /  Verify"
      file="offer60"
      title={"One cut.\nOne cue."}
      note="The agent measures the timing. We check the words on screen."
      at={[490, 437, 900]}
      to={[737, 514, 1312]}
    />,
  ],
  [
    3984,
    "Propose a change",
    <Desk
      section="06  /  Proposal"
      file="test60"
      title={"Hold for\n2 seconds."}
      note="Keep the rest of the spot unchanged."
      to={[1152, 597, 590]}
      aim={[164, 1070, 710, 1266, 533]}
    />,
  ],
  [4240, "Timed A/B comparison", <Comparison />],
  [
    4758,
    "Review the revised file",
    <Desk
      section="07  /  Recut"
      file="versions60"
      title={"One extra\nhold."}
      note="We edited a second file and imported it for review."
      to={[944, 387, 901]}
    />,
  ],
  [
    4983,
    "Re-run the analysis",
    <Desk
      section="07  /  Recut"
      file="revised60"
      title={"5 shots."}
      note="The updated ending clears the warning."
      to={[1150, 690, 510]}
    />,
  ],
  [5231, "Pacing check", <Result />],
  [
    5606,
    "Question",
    <Beat
      title="Will it sell more?"
      sub="Measure the outcome with real viewers."
      invert
    />,
  ],
  [5810, "Testing the edit", <Experiment />],
  [
    6436,
    "From Studio to Campaign",
    <Desk
      section="09  /  Campaign"
      file="test60"
      title={"Can we\nfund it?"}
      note="Bring the proposed edit into the campaign brief."
      at={[1129, 640, 622]}
      aim={[59, 1105, 776, 1280, 625]}
    />,
  ],
  [
    6566,
    "The brief",
    <Desk
      section="09  /  Campaign"
      file="budget60"
      title={"₹1 lakh.\n3 channels."}
      note="Simulated campaign in India. At most 8% of orders can be returned."
      aim={[170, 1292, 237, 671, 471]}
    />,
  ],
  [
    6810,
    "Audit available records",
    <Desk
      section="09  /  Evidence"
      file="audit60"
      title={"18 Dec"}
      note="Only completed reports available by this date can guide the plan."
      at={[720, 450, 1000]}
      to={[720, 344, 668]}
    />,
  ],
  [
    7030,
    "Reject late data",
    <Desk
      section="09  /  Evidence"
      file="audit60"
      title={"2 days\ntoo late."}
      note="IN-44 shows ₹50 per order. It arrived on 20 December."
      at={[720, 510, 723]}
      to={[720, 567, 504]}
      focus={[509, 550, 419, 88]}
    />,
  ],
  [
    7267,
    "The highest click count",
    <Desk
      section="10  /  Filter"
      file="budget60"
      title={"6,200\nclicks."}
      note="Reels recorded 18 returns on 180 orders."
      at={[923, 513, 982]}
      to={[924, 530, 881]}
      focus={[498, 570, 857, 76]}
    />,
  ],
  [
    7494,
    "Apply the return limit",
    <Desk
      section="10  /  Filter"
      file="budget60"
      title={"10% > 8%"}
      note="Reels exceeds the limit. Its allocation falls to zero."
      at={[923, 537, 964]}
      to={[1172, 540, 500]}
      focus={[1086, 569, 265, 73]}
    />,
  ],
  [
    7678,
    "Rank viable channels",
    <Desk
      section="10  /  Rank"
      file="budget60"
      title={"₹120 vs.\n₹150"}
      note="Shorts costs less per order, so it fills first."
      at={[923, 493, 966]}
      to={[918, 441, 910]}
      focus={[502, 423, 848, 145]}
    />,
  ],
  [7930, "Media split", <Split />],
  [
    8204,
    "Cost the test",
    <Desk
      section="11  /  Test cost"
      file="budget60"
      title={"₹22,000"}
      note="₹10,000 per group plus ₹2,000 to set up the test."
      at={[921, 537, 974]}
      to={[912, 663, 921]}
      focus={[501, 656, 846, 146]}
    />,
  ],
  [
    8426,
    "Check the deadline",
    <Desk
      section="11  /  Deadline"
      file="budget60"
      title={"24 Dec"}
      note="Four days live. Two to report. Results arrive a day before the deadline."
      at={[909, 669, 915]}
      to={[822, 690, 683]}
    />,
  ],
  [
    8621,
    "Reduce the budget",
    <Desk
      section="12  /  Replan"
      file="budget60"
      title={"Cut the\nbudget."}
      note="Reduce ₹1 lakh to ₹85,000."
      at={[327, 443, 626]}
      to={wide}
      drag="budget"
    />,
  ],
  [
    8829,
    "Refuse partial funding",
    <Desk
      section="12  /  Replan"
      file="hold60"
      title={"Test\npaused."}
      note="₹10,000 remains. The plan holds that money back."
      to={[923, 580, 920]}
      focus={[500, 656, 850, 147]}
    />,
  ],
  [
    9067,
    "Relax the return ceiling",
    <Desk
      section="12  /  Replan"
      file="hold60"
      title={"8% → 10%"}
      note="Reels now qualifies and takes the first ₹60,000."
      drag="limit"
      at={[680, 434, 1308]}
      to={wide}
    />,
  ],
  [
    9269,
    "Export the plan",
    <Desk
      section="12  /  Export"
      file="change60"
      title={"Trace the\ndecision."}
      note="The JSON export includes spend, reasons and report IDs."
      at={[948, 358, 970]}
      aim={[27, 1310, 141, 988, 407]}
    />,
  ],
  [9374, "AdPilot", <Intro outro />],
];
export const Presentation = () => (
  <AbsoluteFill
    style={{
      background: ink,
      color: "white",
      fontFamily: "Studio,Arial,sans-serif",
    }}
  >
    <Audio
      name="Faster narration and original score"
      src={staticFile("fast-mix.mp3")}
      durationInFrames={9720}
    />
    <Track name="Campaign pitch">
      {cuts.map(([from, name, scene], i) => (
        <Sequence
          name={name}
          key={from}
          from={from}
          durationInFrames={(cuts[i + 1]?.[0] ?? 9720) - from}
        >
          <div
            style={{
              position: "absolute",
              width: 1920,
              height: 1080,
              transformOrigin: "top left",
              transform: "scale(1.5)",
              overflow: "hidden",
            }}
          >
            {scene}
          </div>
        </Sequence>
      ))}
    </Track>
  </AbsoluteFill>
);
