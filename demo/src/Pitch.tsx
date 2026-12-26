import {
  AbsoluteFill,
  CanvasImage,
  Easing,
  Interactive,
  Sequence,
  Track,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Audio, Video } from "@remotion/media";
import {
  Copy,
  Detail,
  End,
  Playback,
  Pointer,
  Screen,
  Upload,
} from "./Composition";
import { motion } from "./motion";

const green = "#cefb68",
  dark = "#101111",
  muted = "#c1c6c3";
const speed = {
  extrapolateLeft: "clamp",
  extrapolateRight: "clamp",
  easing: Easing.bezier(0.2, 0.86, 0.22, 1),
} as const;
const Spot = ({ start = 0, rate = 1 }: { start?: number; rate?: number }) => (
  <Video
    name="Sola spot"
    src={staticFile("sola.mp4")}
    muted
    trimBefore={start}
    playbackRate={rate}
    objectFit="cover"
    style={{ width: "100%", height: "100%" }}
  />
);
const ImageView = ({ file }: { file: string }) => (
  <CanvasImage
    name="Product capture"
    src={staticFile(file + ".png")}
    style={{ width: 1440, height: 900 }}
  />
);
const Kicker = ({ children }: { children: string }) => (
  <div
    style={{
      color: green,
      fontWeight: 610,
      letterSpacing: 4,
      fontSize: 26,
      textTransform: "uppercase",
    }}
  >
    {children}
  </div>
);
const Slide = ({
  name,
  title,
  sub,
  children,
}: {
  name: string;
  title: string;
  sub: string;
  children: React.ReactNode;
}) => (
  <>
    <Copy step={name} title={title} detail={sub} />
    <Screen>{children}</Screen>
  </>
);
export const Beat = ({
  title,
  sub,
  invert = false,
}: {
  title: string;
  sub: string;
  invert?: boolean;
}) => {
  const f = (useCurrentFrame() * 24) / useVideoConfig().fps;
  return (
    <AbsoluteFill
      style={{
        background: invert ? green : dark,
        color: invert ? dark : "white",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <Interactive.Div
        name="Headline"
        style={{
          fontSize: 142,
          lineHeight: 1.04,
          fontWeight: 685,
          letterSpacing: "-.065em",
          whiteSpace: "pre-line",
          textAlign: "center",
          translate: interpolate(f, [0, 14], ["0px 72px", "0px 0px"], speed),
        }}
      >
        {title}
      </Interactive.Div>
      <Interactive.Div
        name="Supporting line"
        style={{
          fontSize: 46,
          letterSpacing: "-.03em",
          marginTop: 46,
          opacity: interpolate(f, [7, 17], [0, 1], speed),
          color: invert ? dark : green,
        }}
      >
        {sub}
      </Interactive.Div>
    </AbsoluteFill>
  );
};
const Product = ({
  label,
  title,
  sub,
  at,
}: {
  label: string;
  title: string;
  sub: string;
  at: number;
}) => (
  <AbsoluteFill>
    <div
      style={{
        position: "absolute",
        left: 830,
        top: 0,
        width: 1090,
        height: 1080,
        overflow: "hidden",
      }}
    >
      <Spot start={at} />
    </div>
    <div style={{ position: "absolute", left: 106, top: 192, width: 670 }}>
      <Kicker>{label}</Kicker>
      <div
        style={{
          fontSize: 113,
          fontWeight: 660,
          letterSpacing: "-.063em",
          lineHeight: 1.02,
          whiteSpace: "pre-line",
          marginTop: 98,
        }}
      >
        {title}
      </div>
      <div
        style={{
          fontSize: 42,
          lineHeight: 1.3,
          color: muted,
          letterSpacing: "-.03em",
          marginTop: 58,
          width: 600,
        }}
      >
        {sub}
      </div>
    </div>
  </AbsoluteFill>
);

const Dilemma = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "100px 112px" }}>
      <Kicker>01 / The problem</Kicker>
      <div
        style={{
          fontSize: 94,
          fontWeight: 640,
          letterSpacing: "-.06em",
          marginTop: 32,
        }}
      >
        One edit before launch.
      </div>
      <div style={{ display: "flex", gap: 38, marginTop: 62 }}>
        <div style={{ width: 824 }}>
          <div style={{ height: 464, borderRadius: 22, overflow: "hidden" }}>
            <Spot start={17} />
          </div>
          <div style={{ fontSize: 43, letterSpacing: "-.03em", marginTop: 28 }}>
            Editor <span style={{ color: green }}>“Keep the pace.”</span>
          </div>
        </div>
        <div
          style={{
            width: 824,
            opacity: interpolate(f, [43, 56], [0.25, 1], speed),
          }}
        >
          <div style={{ height: 464, borderRadius: 22, overflow: "hidden" }}>
            <Video
              name="Offer"
              src={staticFile("sola.mp4")}
              trimBefore={258}
              muted
              playbackRate={0.22}
              style={{ width: 824, height: 464 }}
            />
          </div>
          <div style={{ fontSize: 43, letterSpacing: "-.03em", marginTop: 28 }}>
            Sales{" "}
            <span style={{ color: green }}>“Make the offer clearer.”</span>
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
const Stack = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "102px 116px" }}>
      <Kicker>02 / How we built it</Kicker>
      <div
        style={{
          fontWeight: 660,
          fontSize: 97,
          letterSpacing: "-.055em",
          marginTop: 30,
        }}
      >
        A review agent in the browser.
      </div>
      <div style={{ display: "flex", gap: 100, marginTop: 69 }}>
        <div style={{ width: 780 }}>
          {[
            ["JavaScript + Vite", "Interface and build", 0],
            ["Canvas API", "Frame extraction", 57],
            ["TensorFlow.js", "MobileNet V2 inference", 126],
            ["Decision rules", "Select a test", 192],
          ].map(([a, b, frame], i) => (
            <div
              key={a}
              style={{
                opacity: interpolate(
                  f,
                  [+frame, +frame + 10],
                  [0.22, 1],
                  speed,
                ),
                display: "flex",
                alignItems: "center",
                gap: 35,
                height: 144,
                borderTop: "1px solid #535550",
              }}
            >
              <span
                style={{ color: green, fontFamily: "monospace", fontSize: 30 }}
              >
                0{i + 1}
              </span>
              <div>
                <div
                  style={{
                    fontSize: 48,
                    fontWeight: 560,
                    letterSpacing: "-.045em",
                  }}
                >
                  {a}
                </div>
                <div style={{ fontSize: 28, color: muted, marginTop: 6 }}>
                  {b}
                </div>
              </div>
            </div>
          ))}
        </div>
        <div
          style={{
            position: "relative",
            width: 806,
            height: 570,
            overflow: "hidden",
            borderRadius: 22,
          }}
        >
          <Sequence durationInFrames={62}>
            <Spot start={74} />
          </Sequence>
          <Sequence from={62} durationInFrames={127}>
            <CanvasImage
              src={staticFile("samples.jpg")}
              style={{
                height: 570,
                width: 1351,
                translate: interpolate(
                  f,
                  [62, 187],
                  ["0px 0px", "-540px 0px"],
                  speed,
                ),
              }}
            />
          </Sequence>
          <Sequence from={189}>
            <div
              style={{
                position: "absolute",
                left: -1630,
                top: -719,
                scale: 1.74,
                transformOrigin: "top left",
              }}
            >
              <ImageView file="plan" />
            </div>
          </Sequence>
        </div>
      </div>
    </AbsoluteFill>
  );
};
export const Features = () => {
  const f = (useCurrentFrame() * 24) / useVideoConfig().fps;
  const count = Math.min(48, Math.floor(f / 2) + 1);
  return (
    <AbsoluteFill style={{ padding: "95px 110px" }}>
      <Kicker>04 / Inside the analysis</Kicker>
      <div
        style={{
          fontSize: 89,
          fontWeight: 650,
          letterSpacing: "-.06em",
          marginTop: 34,
        }}
      >
        {f < 114
          ? "Twelve seconds of footage."
          : "From pixels to visual features."}
      </div>
      <div
        style={{
          position: "absolute",
          left: 112,
          top: 325,
          width: 1320,
          height: 557,
          overflow: "hidden",
          borderRadius: 18,
        }}
      >
        <CanvasImage
          name="Sampled video frames"
          src={staticFile("samples.jpg")}
          style={{ width: 1320, height: 557 }}
        />
        {Array.from({ length: 48 }, (_, i) => (
          <div
            key={i}
            style={{
              position: "absolute",
              left: (i % 8) * 165,
              top: Math.floor(i / 8) * 92.83,
              width: 165,
              height: 93,
              background: i < count ? "transparent" : "#1c1e1c",
              border:
                i === count - 1 ? "5px solid #cefb68" : "2px solid #101111",
            }}
          />
        ))}
      </div>
      <div style={{ position: "absolute", left: 1490, top: 395 }}>
        <div
          style={{
            fontSize: 140,
            color: green,
            fontWeight: 650,
            letterSpacing: "-.065em",
          }}
        >
          {count}
        </div>
        <div style={{ fontSize: 39 }}>frames</div>
        <div
          style={{ marginTop: 76, fontSize: 31, lineHeight: 1.5, color: muted }}
        >
          {f < 115 ? "4 per second" : "MobileNet V2"}
        </div>
      </div>
    </AbsoluteFill>
  );
};
export const Graph = () => {
  const f = (useCurrentFrame() * 24) / useVideoConfig().fps;
  return (
    <AbsoluteFill style={{ padding: "96px 112px" }}>
      <Kicker>04 / Scene detection</Kicker>
      <div
        style={{
          fontSize: 82,
          letterSpacing: "-.055em",
          fontWeight: 640,
          marginTop: 32,
        }}
      >
        Where does one shot become another?
      </div>
      <div style={{ marginTop: 88, fontSize: 33, color: muted }}>
        Change between sampled frames
      </div>
      <div
        style={{
          display: "flex",
          position: "relative",
          alignItems: "end",
          height: 242,
          width: 1680,
          borderBottom: "2px solid #70746b",
        }}
      >
        {motion.map((m, i) => (
          <div
            key={i}
            style={{
              width: 27,
              marginRight: 8,
              background:
                [12, 20, 28, 43].includes(i) && f > 93 ? green : "#878e84",
              height: interpolate(
                f,
                [i * 1.8, 12 + i * 1.8],
                [0, m * 1300],
                speed,
              ),
            }}
          />
        ))}
      </div>
      <div style={{ display: "flex", gap: 5, width: 1680, marginTop: 30 }}>
        {[0, 3, 5, 7, 10.75].map((t, i) => (
          <div
            key={t}
            style={{
              flex: [3, 5, 7, 10.75, 12][i] - t + " 1 0px",
              minWidth: 0,
              opacity: interpolate(f, [89 + 9 * i, 100 + 9 * i], [0, 1], speed),
            }}
          >
            <div
              style={{
                height: 110,
                overflow: "hidden",
                borderRadius: 7,
                position: "relative",
              }}
            >
              <div
                style={{
                  position: "absolute",
                  left: -65,
                  top: -197,
                  scale: 1.2,
                  transformOrigin: "top left",
                  translate: "0 -60px",
                }}
              >
                <ImageView file={i === 4 ? "ending" : "review"} />
              </div>
              <div
                style={{
                  background: "#202120",
                  position: "absolute",
                  inset: 0,
                  overflow: "hidden",
                }}
              >
                <CanvasImage
                  src={staticFile("samples.jpg")}
                  style={{
                    position: "absolute",
                    width: 3840,
                    height: 1620,
                    left: -480 * ([0, 13, 22, 31, 46][i] % 8),
                    top: -270 * Math.floor([0, 13, 22, 31, 46][i] / 8) - 59,
                  }}
                />
              </div>
            </div>
            <div style={{ fontSize: 27, marginTop: 15, color: green }}>
              {t}s
            </div>
          </div>
        ))}
      </div>
      <div style={{ fontSize: 29, marginTop: 55, color: muted }}>
        The agent combines pixel changes with visual similarity to identify five
        shots.
      </div>
    </AbsoluteFill>
  );
};
const Metrics = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "109px 116px" }}>
      <Kicker>05 / The review</Kicker>
      <div
        style={{
          fontSize: 99,
          fontWeight: 645,
          letterSpacing: "-.062em",
          marginTop: 31,
        }}
      >
        What goes into the score?
      </div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 165,
          marginTop: 98,
        }}
      >
        <div
          style={{
            position: "relative",
            width: 510,
            height: 510,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            flexDirection: "column",
          }}
        >
          <svg
            width={510}
            height={510}
            style={{ position: "absolute", rotate: "-90deg" }}
          >
            <circle
              cx={255}
              cy={255}
              r={228}
              stroke="#363933"
              strokeWidth={30}
              fill="none"
            />
            <circle
              pathLength={100}
              cx={255}
              cy={255}
              r={228}
              stroke={green}
              strokeLinecap="round"
              strokeDasharray={interpolate(f, [0, 45], [0, 73], speed) + " 100"}
              strokeWidth={30}
              fill="none"
            />
          </svg>
          <div
            style={{ fontSize: 175, fontWeight: 620, letterSpacing: "-.06em" }}
          >
            {Math.round(interpolate(f, [0, 45], [0, 73], speed))}
          </div>
          <div style={{ fontSize: 34, color: muted }}>out of 100</div>
        </div>
        <div style={{ width: 915 }}>
          {[
            ["Opening", 82, 40, 28],
            ["Contrast", 63, 30, 105],
            ["Pacing", 71, 30, 165],
          ].map(([key, val, wt, t]) => (
            <div
              key={key}
              style={{
                marginBottom: 43,
                opacity: interpolate(f, [+t, +t + 12], [0.35, 1], speed),
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  fontSize: 48,
                  letterSpacing: "-.04em",
                }}
              >
                {key}
                <span
                  style={{
                    fontSize: 28,
                    color: muted,
                    marginLeft: 21,
                    letterSpacing: 0,
                  }}
                >
                  {wt}% weight
                </span>
                <span style={{ marginLeft: "auto" }}>{val}</span>
              </div>
              <div
                style={{
                  height: 15,
                  marginTop: 18,
                  background: "#383b35",
                  borderRadius: 10,
                }}
              >
                <div
                  style={{
                    height: 15,
                    width:
                      interpolate(f, [+t, 25 + Number(t)], [0, +val], speed) +
                      "%",
                    background: green,
                    borderRadius: 10,
                  }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
    </AbsoluteFill>
  );
};
const Zoom = ({
  label,
  title,
  sub,
  file,
  target,
}: {
  label: string;
  title: string;
  sub: string;
  file: string;
  target: "test" | "insight" | "export";
}) => (
  <>
    <Detail image={file + ".png"} target={target} />
    <div
      style={{
        position: "absolute",
        inset: "0 760px 0 0",
        background: "linear-gradient(90deg,#101111 52%,transparent)",
      }}
    />
    <Copy step={label} title={title} detail={sub} />
  </>
);
const SideBySide = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "100px 116px" }}>
      <Kicker>06 / A/B preview</Kicker>
      <div
        style={{
          fontSize: 92,
          fontWeight: 625,
          letterSpacing: "-.058em",
          marginTop: 21,
        }}
      >
        Same offer. Two endings.
      </div>
      <div style={{ display: "flex", gap: 42, marginTop: 74 }}>
        {[0, 1].map((i) => (
          <div key={i}>
            <div
              style={{
                fontSize: 37,
                fontWeight: 510,
                marginBottom: 23,
                color: i ? green : "white",
              }}
            >
              {i
                ? "B    /    Extended   ·   2s"
                : "A    /    Original   ·   1.25s"}
            </div>
            <div
              style={{
                width: 823,
                height: 463,
                overflow: "hidden",
                borderRadius: 18,
                position: "relative",
                background: "#222423",
              }}
            >
              <AbsoluteFill
                style={{
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 43,
                  color: muted,
                }}
              >
                End of ad
              </AbsoluteFill>
              <Sequence durationInFrames={151}>
                <Spot start={212} rate={0.5} />
              </Sequence>
              {i === 1 && (
                <Sequence from={151} durationInFrames={36}>
                  <CanvasImage
                    name="Extended hold"
                    src={staticFile("last.jpg")}
                    style={{ width: 823, height: 463 }}
                  />
                </Sequence>
              )}
              <Sequence from={206}>
                <CanvasImage
                  name="Compare the card"
                  src={staticFile("last.jpg")}
                  style={{ width: 823, height: 463, opacity: i ? 1 : 0.4 }}
                />
              </Sequence>
            </div>
            <div style={{ height: 9, background: "#303130", marginTop: 22 }}>
              <div
                style={{
                  width:
                    interpolate(f, [91, 151 + i * 36], [0, 100], {
                      extrapolateRight: "clamp",
                      extrapolateLeft: "clamp",
                    }) + "%",
                  height: 9,
                  background: i ? green : "white",
                }}
              />
            </div>
          </div>
        ))}
      </div>
      <div style={{ fontSize: 32, color: muted, marginTop: 44 }}>
        {f < 91
          ? "Both versions start together."
          : f < 206
            ? "Closing shot  /  Half-speed replay"
            : "B gives viewers 0.75s more to read the offer."}
      </div>
    </AbsoluteFill>
  );
};
export const Result = () => {
  const f = (useCurrentFrame() * 24) / useVideoConfig().fps;
  return (
    <AbsoluteFill style={{ padding: "108px 118px" }}>
      <Kicker>07 / Second review</Kicker>
      <div
        style={{
          fontSize: 91,
          fontWeight: 630,
          letterSpacing: "-.058em",
          marginTop: 33,
        }}
      >
        The pacing check changed.
      </div>
      <div style={{ display: "flex", gap: 70, marginTop: 90 }}>
        {["Original", "Extended"].map((a, i) => (
          <div key={a} style={{ width: 805 }}>
            <div style={{ fontSize: 39, color: i ? green : "white" }}>
              {a} ending
            </div>
            <div
              style={{
                fontSize: 172,
                letterSpacing: "-.07em",
                lineHeight: 1.3,
                fontWeight: 620,
              }}
            >
              {i ? Math.round(interpolate(f, [35, 85], [71, 96], speed)) : 71}
              <span
                style={{ color: muted, fontSize: 48, letterSpacing: "-.04em" }}
              >
                {" "}
                / 100
              </span>
            </div>
            <div
              style={{ height: 19, borderRadius: 20, background: "#383b36" }}
            >
              <div
                style={{
                  width:
                    (i ? interpolate(f, [35, 85], [71, 96], speed) : 71) + "%",
                  background: i ? green : "#ff9959",
                  height: "100%",
                  borderRadius: 20,
                }}
              />
            </div>
            <div style={{ fontSize: 36, marginTop: 30, color: muted }}>
              {i
                ? "2 seconds  ·  Steady finish"
                : "1.25 seconds  ·  Short ending"}
            </div>
          </div>
        ))}
      </div>
      <div
        style={{
          fontSize: 41,
          marginTop: 109,
          color: green,
          opacity: interpolate(f, [87, 104], [0, 1], speed),
        }}
      >
        Both edits still need a test with real viewers.
      </div>
    </AbsoluteFill>
  );
};
export const Experiment = () => {
  const f = (useCurrentFrame() * 24) / useVideoConfig().fps;
  return (
    <AbsoluteFill style={{ padding: "105px 116px" }}>
      <Kicker>08 / Proposed campaign test</Kicker>
      <div
        style={{
          fontSize: 91,
          letterSpacing: "-.055em",
          fontWeight: 645,
          marginTop: 28,
        }}
      >
        Will more people finish the ad?
      </div>
      <div style={{ display: "flex", gap: 14, marginTop: 89 }}>
        {["A   /   Original", "B   /   Extended"].map((a, i) => (
          <div
            key={a}
            style={{
              width: 834,
              background: i ? green : "#2b2d2b",
              color: i ? dark : "white",
              padding: 44,
              borderRadius: 15,
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              fontSize: 37,
            }}
          >
            {a}
            <span
              style={{ fontSize: 74, fontWeight: 610, letterSpacing: "-.06em" }}
            >
              50%
            </span>
          </div>
        ))}
      </div>
      {[
        "Equal budgets and the same placement",
        "Compare video completion rates",
        "Keep cost per order from rising",
      ].map((label, i) => (
        <div
          key={label}
          style={{
            borderBottom: "1px solid #444746",
            fontSize: 45,
            letterSpacing: "-.035em",
            padding: "30px 0",
            opacity: interpolate(
              f,
              [34 + i * 56, 48 + i * 56],
              [0.2, 1],
              speed,
            ),
          }}
        >
          <span style={{ color: green, marginRight: 35 }}>0{i + 1}</span>
          {label}
        </div>
      ))}
    </AbsoluteFill>
  );
};
export const Pitch = () => (
  <AbsoluteFill
    style={{
      background: dark,
      color: "white",
      fontFamily: "Studio, Arial, sans-serif",
    }}
  >
    <Audio
      name="Narration and original instrumental"
      src={staticFile("pitch-mix.mp3")}
      durationInFrames={4272}
    />
    <Track name="Hackathon pitch">
      <Sequence name="Opening challenge" durationInFrames={75}>
        <Beat
          title={"Watch the last\nthree seconds."}
          sub="AdPilot   /   AI Agent Hackathon 2026"
        />
      </Sequence>
      <Video
        name="The original ending"
        muted
        from={75}
        durationInFrames={72}
        trimBefore={216}
        src={staticFile("sola.mp4")}
        style={{ width: 1920, height: 1080 }}
      />
      <Sequence name="Recall" from={147} durationInFrames={81}>
        <Beat
          title="Did you catch it?"
          sub="What did the ad ask you to do?"
          invert
        />
      </Sequence>
      <Sequence name="Product memory" from={228} durationInFrames={96}>
        <Product
          label="Sola   /   Citrus Rush"
          title={"You saw\nthe can."}
          sub="You probably remember the orange slices, too."
          at={130}
        />
      </Sequence>
      <Sequence name="The missed offer" from={324} durationInFrames={132}>
        <Slide
          name="SOLA   /   12s SPOT"
          title={"What\nabout the\noffer?"}
          sub="The call to action appears in the last shot."
        >
          <AbsoluteFill style={{ justifyContent: "center" }}>
            <CanvasImage
              src={staticFile("last.jpg")}
              style={{ width: 1440, height: 810 }}
            />
            <div
              style={{
                position: "absolute",
                left: 117,
                top: 622,
                width: 284,
                height: 96,
                border: "6px solid #cefb68",
                borderRadius: 60,
              }}
            />
          </AbsoluteFill>
        </Slide>
      </Sequence>
      <Sequence name="Problem statement" from={456} durationInFrames={120}>
        <Product
          label="01   /   Problem statement"
          title={"Which edit\nis worth\ntesting?"}
          sub="Small teams have to choose what to fix before spending their ad budget."
          at={0}
        />
      </Sequence>
      <Sequence name="Conflicting priorities" from={576} durationInFrames={120}>
        <Dilemma />
      </Sequence>
      <Sequence name="A single decision" from={696} durationInFrames={120}>
        <Beat
          title={"What should\nwe change first?"}
          sub="One campaign. One edit. A limited budget."
          invert
        />
      </Sequence>
      <Sequence name="Introducing AdPilot" from={816} durationInFrames={96}>
        <End />
      </Sequence>
      <Sequence name="Our solution" from={912} durationInFrames={114}>
        <Slide
          name="02   /   OUR SOLUTION"
          title={"A video\nreview\nagent."}
          sub="Find the moment, inspect the evidence and preview a test."
        >
          <ImageView file="review" />
        </Slide>
      </Sequence>
      <Sequence name="Technology stack" from={1026} durationInFrames={258}>
        <Stack />
      </Sequence>
      <Sequence name="Review the source" from={1284} durationInFrames={96}>
        <Product
          label="03   /   Product demo"
          title={"A real\nvideo in."}
          sub="Sola — Citrus Rush   /   12s"
          at={0}
        />
      </Sequence>
      <Sequence name="Upload" from={1380} durationInFrames={84}>
        <Upload step="03   /   IMPORT" />
      </Sequence>
      <Sequence name="Local inference" from={1464} durationInFrames={96}>
        <Slide
          name="03   /   LOCAL ANALYSIS"
          title={"Private by\ndesign."}
          sub="Video processing stays in the browser."
        >
          <Video
            muted
            src={staticFile("processing.mp4")}
            trimBefore={1}
            style={{ width: 1440, height: 900 }}
          />
        </Slide>
      </Sequence>
      <Sequence name="Actual playback" from={1560} durationInFrames={180}>
        <Playback />
      </Sequence>
      <Sequence name="Feature extraction" from={1740} durationInFrames={240}>
        <Features />
      </Sequence>
      <Sequence name="Cut detection" from={1980} durationInFrames={216}>
        <Graph />
      </Sequence>
      <Sequence name="Scoring breakdown" from={2196} durationInFrames={228}>
        <Metrics />
      </Sequence>
      <Sequence name="Score interpretation" from={2424} durationInFrames={132}>
        <Slide
          name="05   /   FINDINGS"
          title={"73 out\nof 100."}
          sub="This score describes visual editing choices. Sales depend on customer behavior."
        >
          <ImageView file="review" />
        </Slide>
      </Sequence>
      <Sequence name="Jump to timestamp" from={2556} durationInFrames={96}>
        <Zoom
          label="05   /   FINDINGS"
          title={"Check the\nlast cut."}
          sub="The agent points to a short closing shot."
          file="review"
          target="insight"
        />
      </Sequence>
      <Sequence name="Final shot" from={2652} durationInFrames={108}>
        <Slide
          name="05   /   INSPECT"
          title={"10.75s"}
          sub="The timestamp jumps straight to the closing shot."
        >
          <ImageView file="ending" />
        </Slide>
      </Sequence>
      <Sequence name="Read the offer" from={2760} durationInFrames={120}>
        <Video
          muted
          src={staticFile("sola.mp4")}
          trimBefore={258}
          playbackRate={0.24}
          style={{ width: 1920, height: 1080 }}
        />
      </Sequence>
      <Sequence name="Human verification" from={2880} durationInFrames={96}>
        <Slide
          name="05   /   VERIFY"
          title={"1.25s to\nread it."}
          sub="The agent measures shot length. The reviewer checks the message."
        >
          <ImageView file="ending" />
          <Sequence from={53} layout="none">
            <Pointer x={1083} y={430} fromX={600} fromY={570} />
          </Sequence>
        </Slide>
      </Sequence>
      <Sequence name="Proposal" from={2976} durationInFrames={132}>
        <Zoom
          label="06   /   THE PROPOSAL"
          title={"Hold for\n2 seconds."}
          sub="Keep the opening, offer and audience the same."
          file="plan"
          target="test"
        />
      </Sequence>
      <Sequence name="Side by side" from={3108} durationInFrames={246}>
        <SideBySide />
      </Sequence>
      <Sequence name="Second file" from={3354} durationInFrames={108}>
        <Slide
          name="07   /   SECOND REVIEW"
          title={"A second\ncut."}
          sub="We added 0.75s to the final shot and imported the new video."
        >
          <ImageView file="versions" />
        </Slide>
      </Sequence>
      <Sequence name="Evidence after rerun" from={3462} durationInFrames={120}>
        <Slide
          name="07   /   SECOND REVIEW"
          title={"Five shots.\nA steady\nfinish."}
          sub="The warning clears on the revised file."
        >
          <ImageView file="extended" />
        </Slide>
      </Sequence>
      <Sequence name="Pacing comparison" from={3582} durationInFrames={162}>
        <Result />
      </Sequence>
      <Sequence name="Limits" from={3744} durationInFrames={66}>
        <Beat
          title="Will it sell more?"
          sub="That’s still an open question."
          invert
        />
      </Sequence>
      <Sequence name="Export" from={3810} durationInFrames={126}>
        <Zoom
          label="08   /   NEXT STEPS"
          title={"Export the\ntest plan."}
          sub="Share the proposed change and its timestamp with the team."
          file="plan"
          target="export"
        />
      </Sequence>
      <Sequence name="How to evaluate it" from={3936} durationInFrames={240}>
        <Experiment />
      </Sequence>
      <Sequence name="Close" from={4176} durationInFrames={96}>
        <End />
      </Sequence>
    </Track>
  </AbsoluteFill>
);
