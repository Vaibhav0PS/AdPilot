import {
  AbsoluteFill,
  CanvasImage,
  Sequence,
  interpolate,
  Easing,
  staticFile,
  useCurrentFrame,
  Track,
} from "remotion";
import { Video, Audio } from "@remotion/media";
import { Mark, Pointer } from "./Composition";
import { cuts } from "./Presentation";
import { dialogue } from "./case-captions";

const paper = "#f7f2df",
  ink = "#111512",
  green = "#cefb68",
  red = "#db3d19",
  orange = "#ff723e";
const move = (f: number, a: number, b: number, x = 0, y = 1) =>
  interpolate(f, [a, b], [x, y], {
    easing: Easing.bezier(0.18, 0.84, 0.23, 1),
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
const tag: React.CSSProperties = {
  fontSize: 28,
  fontWeight: 650,
  letterSpacing: 3,
  textTransform: "uppercase",
};
const title: React.CSSProperties = {
  fontWeight: 680,
  lineHeight: 0.99,
  letterSpacing: "-.065em",
  fontSize: 110,
};
const shell: React.CSSProperties = {
  fontFamily: "Studio,Arial,sans-serif",
  backgroundColor: ink,
  color: paper,
  fontVariantNumeric: "tabular-nums",
};
const Header = ({ name, light = false }: { name: string; light?: boolean }) => (
  <div
    style={{
      ...tag,
      display: "flex",
      justifyContent: "space-between",
      alignItems: "center",
      color: light ? ink : paper,
      borderBottom: "2px solid " + (light ? "#15191360" : "#f7f2df50"),
      paddingBottom: 29,
    }}
  >
    <div style={{ display: "flex", alignItems: "center", gap: 24 }}>
      <div
        style={{
          width: 19,
          height: 19,
          backgroundColor: light ? red : green,
          borderRadius: "50%",
        }}
      />
      {name}
    </div>
    <span style={{ fontSize: 23 }}>SOLA / SIMULATED CAMPAIGN</span>
  </div>
);

const Buyer = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ background: paper, color: ink }}>
      <div
        style={{
          position: "absolute",
          left: 990,
          top: 0,
          width: 930,
          height: 1080,
          overflow: "hidden",
        }}
      >
        <CanvasImage
          src={staticFile("launch.jpg")}
          style={{
            height: "100%",
            width: "100%",
            objectFit: "cover",
            transform: "scale(" + move(f, 0, 62, 1.23, 1) + ")",
          }}
        />
      </div>
      <div style={{ padding: "93px 102px", height: 900, width: 820 }}>
        <div style={{ ...tag, color: red }}>
          Sola Beverages &nbsp; / &nbsp; Launch day
        </div>
        <div style={{ ...title, marginTop: 98, fontSize: 92 }}>
          You're buying
          <br />
          the next ad.
        </div>
        <div
          style={{
            marginTop: 92,
            opacity: move(f, 122, 145),
            transform: "translateY(" + move(f, 122, 154, 40, 0) + "px)",
          }}
        >
          <div style={{ fontSize: 37 }}>Available budget</div>
          <div style={{ ...title, fontSize: 147, marginTop: 26 }}>
            ₹1,00,000
          </div>
        </div>
        <div style={{ ...tag, position: "absolute", top: 860, fontSize: 23 }}>
          A simulated campaign
        </div>
      </div>
    </AbsoluteFill>
  );
};

const Bid = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "69px 111px" }}>
      <Header name="The media buyer’s view" />
      <div
        style={{
          position: "absolute",
          right: 155,
          top: 244,
          width: 727,
          height: 610,
          transform: "rotate(-4deg)",
          overflow: "hidden",
          opacity: move(f, 0, 32),
        }}
      >
        <CanvasImage
          src={staticFile("launch.jpg")}
          style={{ width: 727, height: 610, objectFit: "cover" }}
        />
      </div>
      <div style={{ display: "flex", gap: 96, marginTop: 100 }}>
        <div style={{ width: 815 }}>
          <div style={{ fontSize: 39, marginBottom: 16, color: "#cbcdbf" }}>
            Reels
          </div>
          <div style={{ ...title, fontSize: 172, color: green }}>
            {Math.round(move(f, 0, 67, 0, 6200)).toLocaleString("en-US")}
          </div>
          <div style={{ fontSize: 54, letterSpacing: "-.04em" }}>clicks</div>
          <div style={{ marginTop: 86, opacity: move(f, 142, 165) }}>
            <div
              style={{
                borderTop: "2px solid #777",
                paddingTop: 24,
                display: "flex",
                justifyContent: "space-between",
                fontSize: 31,
                marginBottom: 19,
              }}
            >
              <span>Channel</span>
              <span>Cost per order</span>
            </div>
            {["Reels", "Shorts", "Stories"].map((name, i) => (
              <div
                key={name}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  marginTop: 9,
                  fontSize: 40,
                  color: i === 0 ? green : paper,
                }}
              >
                <span>{name}</span>
                <strong>₹{[100, 120, 150][i]}</strong>
              </div>
            ))}
          </div>
        </div>
        <div
          style={{
            position: "relative",
            width: 730,
            height: 670,
            backgroundColor: paper,
            color: ink,
            transform:
              "translateY(" + move(f, 219, 277, 1020, 0) + "px) rotate(3deg)",
            padding: 57,
          }}
        >
          <div
            style={{ ...tag, display: "flex", justifyContent: "space-between" }}
          >
            <span>Media order</span>
            <span>018</span>
          </div>
          <div
            style={{ borderBottom: "3px dashed #888575", margin: "36px 0" }}
          />
          <div style={{ fontSize: 43, letterSpacing: "-.04em" }}>
            Proposed spend on Reels
          </div>
          <div style={{ ...title, fontSize: 146, marginTop: 36 }}>₹60,000</div>
          <div style={{ fontSize: 33, marginTop: 28 }}>
            60% of the launch budget
          </div>
          <div
            style={{
              borderBottom: "3px dashed #888575",
              margin: "45px 0 30px",
            }}
          />
          <div style={{ display: "flex", height: 79, gap: 4 }}>
            {Array.from({ length: 78 }, (_, i) => (
              <div
                key={i}
                style={{
                  width: [6, 1, 4, 3, 8, 2, 3][(i * 5) % 7],
                  backgroundColor: ink,
                }}
              />
            ))}
          </div>
          <div
            style={{
              position: "absolute",
              inset: "214px auto auto 65px",
              color: red,
              border: "11px solid " + red,
              borderRadius: 17,
              padding: "18px 34px",
              background: "#f7f2dff5",
              fontSize: 104,
              fontWeight: 810,
              letterSpacing: -4,
              transform:
                "rotate(-13deg) scale(" + move(f, 478, 491, 2.1, 1) + ")",
              opacity: move(f, 477, 489),
            }}
          >
            ON HOLD
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
const Orders = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{ backgroundColor: paper, color: ink, padding: "69px 110px" }}
    >
      <Header name="The returns report" light />
      <div style={{ marginTop: 95, display: "flex", gap: 76 }}>
        <div style={{ width: 996 }}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              fontSize: 39,
              letterSpacing: -1,
              marginBottom: 40,
            }}
          >
            <div>180 orders</div>
            <strong style={{ color: red, opacity: move(f, 117, 134) }}>
              18 returned
            </strong>
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(18,1fr)",
              gap: 9,
            }}
          >
            {Array.from({ length: 180 }, (_, i) => {
              const returned = i >= 162 && f >= 117 + (i - 162) * 1.2;
              return (
                <svg
                  key={i}
                  viewBox="0 0 46 48"
                  width="46"
                  height="47"
                  style={{ opacity: move(f, i * 0.23, i * 0.23 + 9) }}
                >
                  <path
                    fill={returned ? red : ink}
                    d="M1 11 23 1 45 11 45 36 23 47 1 36Z"
                  />
                  <path
                    d="M0 11 23 22 46 11M23 22V48M12 6 34 17V25"
                    fill="none"
                    stroke={paper}
                    strokeWidth={2.5}
                  />
                </svg>
              );
            })}
          </div>
        </div>
        <div style={{ marginTop: 70, opacity: move(f, 184, 209) }}>
          <div style={{ ...tag }}>Return rate</div>
          <div style={{ ...title, color: red, fontSize: 206, marginTop: 24 }}>
            10%
          </div>
          <div
            style={{
              borderTop: "3px solid #141512",
              marginTop: 39,
              paddingTop: 35,
              fontSize: 50,
              fontWeight: 610,
              letterSpacing: -2,
              opacity: move(f, 268, 292),
            }}
          >
            Client limit &nbsp; 8%
          </div>
          <div
            style={{
              ...tag,
              color: red,
              marginTop: 35,
              opacity: move(f, 336, 354),
            }}
          >
            Over the limit
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
const Lag = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "69px 110px" }}>
      <Header name="The industry problem" />
      <div style={{ ...title, fontSize: 94, marginTop: 75 }}>
        The budget can be due
        <br />
        before the results are in.
      </div>
      <div style={{ position: "relative", height: 300, marginTop: 75 }}>
        <div
          style={{
            position: "absolute",
            top: 138,
            height: 3,
            width: move(f, 115, 343, 0, 1670),
            background: "#a5ac9e",
          }}
        />
        {["Click", "Order", "Return"].map((label, i) => (
          <div
            key={label}
            style={{
              position: "absolute",
              left: [0, 950, 1460][i],
              top: 70,
              opacity: move(f, [119, 229, 285][i], [142, 255, 311][i]),
            }}
          >
            <div style={{ fontWeight: 550, fontSize: 45, letterSpacing: -1 }}>
              {label}
            </div>
            <div
              style={{
                marginTop: 2,
                width: 28,
                height: 28,
                background: i === 2 ? orange : green,
                borderRadius: "50%",
              }}
            />
            <div style={{ marginTop: 21, fontSize: 32, color: "#ced3c8" }}>
              {["Day 1", "Day 3", "Day 5"][i]}
            </div>
          </div>
        ))}
        <div
          style={{
            position: "absolute",
            left: 355,
            top: -41,
            borderLeft: "4px dashed " + orange,
            height: 294,
            paddingLeft: 28,
            opacity: move(f, 395, 432),
          }}
        >
          <div style={{ ...tag, color: orange, marginBottom: 16 }}>Day 2</div>
          <div
            style={{
              fontSize: 44,
              lineHeight: 1.1,
              letterSpacing: -2,
              fontWeight: 620,
            }}
          >
            Next budget
            <br />
            committed
          </div>
        </div>
      </div>
      <div style={{ fontSize: 23, color: "#bcc1b9", marginTop: 35 }}>
        Illustrative timing &nbsp; / &nbsp; Google Ads Help · Conversion delays
        and adjustments
      </div>
    </AbsoluteFill>
  );
};
const Gap = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{ background: paper, color: ink, padding: "69px 110px" }}
    >
      <Header name="The creative team’s view" light />
      <div style={{ marginTop: 88, display: "flex", gap: 56 }}>
        {["Sales report", "Video editor"].map((label, i) => (
          <div
            key={label}
            style={{
              width: 815,
              transform:
                "translateY(" + move(f, i * 188, i * 188 + 42, 850, 0) + "px)",
            }}
          >
            <div
              style={{
                fontSize: 41,
                letterSpacing: -1,
                fontWeight: 540,
                marginBottom: 24,
              }}
            >
              {label}
            </div>
            <div
              style={{
                width: 815,
                height: 344,
                position: "relative",
                overflow: "hidden",
                background: ink,
              }}
            >
              {i === 0 ? (
                <div style={{ color: paper, padding: "63px 61px" }}>
                  <div style={{ fontSize: 32 }}>Returned orders</div>
                  <div
                    style={{
                      ...title,
                      color: orange,
                      fontSize: 122,
                      marginTop: 24,
                    }}
                  >
                    18 / 180
                  </div>
                </div>
              ) : (
                <CanvasImage
                  src={staticFile("last.jpg")}
                  style={{ width: 815, height: 459, marginTop: -56 }}
                />
              )}
            </div>
            <div style={{ ...title, fontSize: 65, marginTop: 42 }}>
              {i ? "Can we afford a test?" : "Did they see the offer?"}
            </div>
          </div>
        ))}
      </div>
    </AbsoluteFill>
  );
};
const Reveal = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        alignItems: "center",
        justifyContent: "center",
        paddingBottom: 121,
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 56,
          transform: "translateY(" + move(f, 0, 39, 105, 0) + "px)",
        }}
      >
        <div style={{ transform: "scale(1.9)", display: "flex" }}>
          <Mark />
        </div>
        <span style={{ ...title, fontSize: 213 }}>AdPilot</span>
      </div>
      <div style={{ display: "flex", gap: 43, marginTop: 103 }}>
        {["Inspect the ad", "Price the test", "Allocate spend"].map((t, i) => (
          <div
            key={t}
            style={{
              fontSize: 47,
              letterSpacing: -1.5,
              opacity: move(f, 78 + i * 48, 105 + i * 48),
            }}
          >
            {i > 0 && <span style={{ paddingRight: 40, color: green }}>→</span>}
            {t}
          </div>
        ))}
      </div>
    </AbsoluteFill>
  );
};
const Film = ({ begin }: { begin: number }) => (
  <Video
    muted
    src={staticFile("sola3k.mp4")}
    trimBefore={begin}
    style={{ height: "100%", width: "100%" }}
  />
);
const opening: [number, string, React.ReactNode][] = [
  [0, "Would you fund this ad?", <Film begin={0} />],
  [159, "The brief", <Buyer />],
  [380, "Proposed spend", <Bid />],
  [962, "Returned orders", <Orders />],
  [1377, "Clicks arrive first", <Lag />],
  [1911, "Catch the offer", <Film begin={449} />],
  [2182, "Two tools, one decision", <Gap />],
  [2609, "AdPilot", <Reveal />],
];

export const ranges = [
  [1140, 2897],
  [3110, 3772],
  [3984, 4758],
  [5606, 5810],
  [6436, 9720],
];
export const introFrames = 2916;
const demoStart = introFrames + 741 + 205;
export const lengthInFrames = ranges.reduce(
  (sum, [l, r]) => sum + r - l,
  demoStart,
);
const CaptionBar = () => {
  const f = useCurrentFrame(),
    ms = (f * 1000) / 60;
  const cue = dialogue.find((d) => d.startMs <= ms && ms < d.endMs);
  if (!cue) return null;
  const words = cue.text.split(
    /(₹[\d,]+|[\d.,]+%|6,200|returns report|18 came back|clicks|10.75 seconds|the cheapest orders|two seconds|days later|the next budget|the limit|AdPilot|48 frames|MobileNet|on this device|five shots|test is off|the offer|fifty thousand|ten thousand|last rupee)/gi,
  );
  return (
    <div
      style={{
        position: "absolute",
        bottom: 54,
        width: "100%",
        display: "flex",
        justifyContent: "center",
      }}
    >
      <div
        style={{
          color: "white",
          backgroundColor: "#101111f5",
          borderRadius: 15,
          padding: "13px 32px",
          fontWeight: 620,
          fontSize: 64,
          letterSpacing: "-.025em",
        }}
      >
        {words.map((word, j) => (
          <span key={j} style={{ color: j % 2 ? green : "white" }}>
            {word}
          </span>
        ))}
      </div>
    </div>
  );
};
export const CaseIntro = () => (
  <AbsoluteFill style={shell}>
    <Track name="The industry problem">
      {opening.map(([from, name, view], i) => (
        <Sequence
          key={from}
          name={name}
          from={from}
          durationInFrames={(opening[i + 1]?.[0] ?? introFrames) - from}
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
            {view}
          </div>
        </Sequence>
      ))}
    </Track>
  </AbsoluteFill>
);
export const Gallery = () => (
  <AbsoluteFill style={{ background: "#101111" }}>
    <CanvasImage
      src={staticFile("library-three.png")}
      style={{ width: 2880, height: 1800 }}
    />
    <Sequence from={47} layout="none">
      <Pointer fromX={1570} fromY={1085} x={607} y={997} />
    </Sequence>
  </AbsoluteFill>
);
export const CaseStudy = () => {
  let cursor = demoStart;
  return (
    <AbsoluteFill style={shell}>
      <Audio
        name="Campaign story"
        src={staticFile("launch-mix.mp3")}
        durationInFrames={lengthInFrames}
      />
      <Sequence name="Launch day" durationInFrames={introFrames}>
        <CaseIntro />
      </Sequence>
      <Sequence
        name="Three products, three findings"
        from={introFrames}
        durationInFrames={741}
      >
        <Video
          muted
          src={staticFile("reel.mp4")}
          style={{ width: "100%", height: "100%" }}
        />
      </Sequence>
      <Sequence
        name="Review the library"
        from={introFrames + 741}
        durationInFrames={205}
      >
        <Gallery />
      </Sequence>
      <Track name="The solution">
        {cuts.map(([from, name, view], i) => {
          if (!ranges.some(([first, last]) => from >= first && from < last))
            return null;
          const duration = (cuts[i + 1]?.[0] ?? 9720) - from;
          const at = cursor;
          cursor += duration;
          return (
            <Sequence
              name={name}
              key={name}
              from={at}
              durationInFrames={duration}
            >
              <div
                style={{
                  position: "absolute",
                  width: 1920,
                  height: 1080,
                  transformOrigin: "top left",
                  transform: "scale(1.5)",
                  overflow: "hidden",
                  background: "#101111",
                  color: "white",
                  fontVariantNumeric: "normal",
                }}
              >
                {view}
              </div>
            </Sequence>
          );
        })}
      </Track>
      <CaptionBar />
    </AbsoluteFill>
  );
};
