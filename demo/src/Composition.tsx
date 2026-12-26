import {
  Composition,
  AbsoluteFill,
  CanvasImage,
  Easing,
  Interactive,
  Sequence,
  staticFile,
  Track,
  useCurrentFrame,
  useVideoConfig,
  interpolate,
} from "remotion";
import { Audio, Video } from "@remotion/media";
import { delayRender, continueRender, cancelRender } from "remotion";
const fontGate = delayRender("Loading Inter");
const face = new FontFace("Studio", "url(" + staticFile("inter.woff2") + ")", {
  weight: "100 900",
});
face
  .load()
  .then((font) => {
    document.fonts.add(font);
    continueRender(fontGate);
  })
  .catch(cancelRender);

export const MyComposition = () => (
  <Composition
    id="AdPilot"
    component={Demo}
    width={1920}
    height={1080}
    durationInFrames={1152}
    fps={24}
  />
);

const lime = "#cefb68";
const ink = "#101111";

export const Mark = () => (
  <Interactive.Svg
    name="AdPilot symbol"
    width={98}
    height={90}
    viewBox="0 0 42 38"
  >
    <Interactive.Path
      name="Wings"
      fill={lime}
      d="M1 34 20 3h9L10 34zm14 0L31.5 7 41 34h-9l-3-10-6 10Z"
    />
  </Interactive.Svg>
);

export const Pointer: React.FC<{
  x: number;
  y: number;
  fromX: number;
  fromY: number;
}> = ({ x, y, fromX, fromY }) => {
  const frame = (useCurrentFrame() * 24) / useVideoConfig().fps;
  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: y,
        translate: interpolate(
          frame,
          [0, 24],
          [`${fromX - x}px ${fromY - y}px`, "0px 0px"],
          {
            easing: Easing.bezier(0.55, 0.05, 0.16, 1),
            extrapolateRight: "clamp",
          },
        ),
      }}
    >
      <div
        style={{
          width: 95,
          height: 95,
          position: "absolute",
          left: -47,
          top: -47,
          border: "4px solid #cefb68",
          borderRadius: 100,
          opacity: interpolate(frame, [23, 24, 37], [0, 1, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
          scale: interpolate(frame, [24, 37], [0.1, 1.4], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
        }}
      />
      <Interactive.Svg
        name="Pointer"
        width={42}
        height={55}
        viewBox="0 0 42 55"
        style={{
          filter: "drop-shadow(0px 2px 3px #0006)",
          scale: interpolate(frame, [21, 24, 30], [1, 0.78, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
        }}
      >
        <Interactive.Path
          name="Cursor"
          d="M3 3L37 29H23L31 47L22 51L14 34L3 45Z"
          strokeLinejoin="round"
          stroke={ink}
          strokeWidth="2.5"
          fill="white"
        />
      </Interactive.Svg>
    </div>
  );
};

const Question = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        background: lime,
        color: ink,
        justifyContent: "center",
        alignItems: "center",
        fontWeight: 720,
        fontSize: 192,
        lineHeight: 0.99,
        letterSpacing: "-0.073em",
      }}
    >
      <Interactive.Div
        name="Question"
        style={{
          translate: interpolate(frame, [0, 12], ["0px 100px", "0px 0px"], {
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.12, 0.82, 0.24, 1),
          }),
        }}
      >
        Would you run
      </Interactive.Div>
      <Interactive.Div
        name="Punchline"
        style={{
          opacity: interpolate(frame, [7, 10], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
          translate: interpolate(frame, [7, 18], ["0px 96px", "0px 0px"], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.12, 0.82, 0.24, 1),
          }),
        }}
      >
        this ad?
      </Interactive.Div>
    </AbsoluteFill>
  );
};

export const Copy: React.FC<{
  step: string;
  title: string;
  detail: string;
}> = ({ step, title, detail }) => {
  const frame = useCurrentFrame();
  return (
    <div style={{ position: "absolute", left: 105, top: 180, width: 455 }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 21,
          fontWeight: 670,
          fontSize: 38,
          letterSpacing: "-.045em",
        }}
      >
        <Mark />
        AdPilot
      </div>
      <div
        style={{
          marginTop: 106,
          color: lime,
          fontSize: 24,
          letterSpacing: 3,
          fontWeight: 580,
        }}
      >
        {step}
      </div>
      <Interactive.Div
        name="Headline"
        style={{
          whiteSpace: "pre-line",
          fontSize: 82,
          lineHeight: 1.04,
          fontWeight: 650,
          letterSpacing: "-.061em",
          marginTop: 30,
          translate: interpolate(frame, [0, 14], ["0px 40px", "0px 0px"], {
            easing: Easing.bezier(0.16, 1, 0.3, 1),
            extrapolateRight: "clamp",
          }),
        }}
      >
        {title}
      </Interactive.Div>
      <Interactive.Div
        name="Explanation"
        style={{
          fontSize: 35,
          color: "#c2c6c3",
          lineHeight: 1.29,
          letterSpacing: "-.022em",
          width: 430,
          marginTop: 38,
          opacity: interpolate(frame, [5, 14], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
        }}
      >
        {detail}
      </Interactive.Div>
    </div>
  );
};

export const Screen: React.FC<React.PropsWithChildren> = ({ children }) => (
  <div
    style={{
      position: "absolute",
      left: 586,
      top: 157,
      width: 1440,
      height: 900,
      scale: 0.85,
      transformOrigin: "top left",
      borderRadius: 24,
      overflow: "hidden",
      outline: "2px solid #393c38",
      boxShadow: "0 40px 120px #0008",
    }}
  >
    {children}
  </div>
);

export const Upload = ({ step = "01   /   IMPORT" }: { step?: string }) => {
  const frame = useCurrentFrame();
  return (
    <>
      <Copy
        step={step}
        title={"Drop in\nyour ad."}
        detail="AdPilot reviews video right in your browser."
      />
      <Screen>
        <CanvasImage
          name="Video library"
          src={staticFile("library.png")}
          style={{ width: 1440, height: 900 }}
        />
        <Pointer x={1320} y={45} fromX={686} fromY={414} />
        <Interactive.Div
          name="Source clip"
          style={{
            position: "absolute",
            top: 230,
            left: 427,
            background: "#262727",
            padding: 17,
            borderRadius: 28,
            boxShadow: "0 30px 180px #000a",
            scale: interpolate(frame, [28, 44, 72, 83], [0.03, 1, 1, 0.82], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.bezier(0.12, 0.91, 0.24, 1),
            }),
            opacity: interpolate(frame, [28, 33], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          <Video
            name="Selected ad"
            muted
            src={staticFile("sola.mp4")}
            style={{ width: 552, height: 311, borderRadius: 16 }}
          />
          <div
            style={{ padding: "15px 12px 6px", fontSize: 25, fontWeight: 500 }}
          >
            Sola — Citrus Rush.mp4
          </div>
        </Interactive.Div>
      </Screen>
    </>
  );
};

export const Playback = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        alignItems: "center",
        justifyContent: "center",
        background: "#101111",
      }}
    >
      <div
        style={{
          width: 1440,
          height: 900,
          position: "relative",
          scale: interpolate(
            frame,
            [0, 38, 150, 179],
            [0.85, 1.16, 1.16, 1.4],
            {
              easing: Easing.bezier(0.32, 0, 0.12, 1),
              extrapolateRight: "clamp",
            },
          ),
          translate: interpolate(
            frame,
            [0, 38, 150, 179],
            ["478px 0px", "0px 0px", "0px 0px", "-70px -100px"],
            {
              easing: Easing.bezier(0.32, 0, 0.12, 1),
              extrapolateRight: "clamp",
            },
          ),
        }}
      >
        <Video
          name="Studio playback"
          muted
          src={staticFile("playback.mp4")}
          style={{ width: 1440, height: 900 }}
        />
      </div>
    </AbsoluteFill>
  );
};

export const Detail: React.FC<{
  image: string;
  target: "insight" | "test" | "export";
}> = ({ image, target }) => {
  const frame = useCurrentFrame();
  const zoom = target === "export" ? 2.35 : 1.78;
  const offset = target === "export" ? -186 : -668;
  return (
    <div
      style={{
        position: "absolute",
        top: 0,
        left: 0,
        width: 1440,
        height: 900,
        transformOrigin: "top left",
        scale: interpolate(frame, [0, 17], [1.48, zoom], {
          easing: Easing.bezier(0.16, 1, 0.3, 1),
          extrapolateRight: "clamp",
        }),
        translate: interpolate(
          frame,
          [0, 17],
          [
            "-290px 0px",
            `${(target === "export" ? 740 : 976) - zoom * 922}px ${offset}px`,
          ],
          { extrapolateRight: "clamp", easing: Easing.bezier(0.16, 1, 0.3, 1) },
        ),
      }}
    >
      <CanvasImage
        name="Browser view"
        src={staticFile(image)}
        style={{ width: 1440, height: 900 }}
      />
      {target === "insight" && (
        <Sequence name="Jump to 10.75 seconds" from={53} layout="none">
          <Pointer x={1315} y={708} fromX={960} fromY={520} />
        </Sequence>
      )}
      {target === "test" && (
        <Sequence name="Open comparison" from={56} layout="none">
          <Pointer x={1058} y={708} fromX={1230} fromY={506} />
        </Sequence>
      )}
      {target === "export" && (
        <Sequence name="Download brief" from={50} layout="none">
          <Pointer x={1307} y={147} fromX={1080} fromY={339} />
        </Sequence>
      )}
    </div>
  );
};

export const Compare = () => {
  return (
    <AbsoluteFill style={{ alignItems: "center" }}>
      <Interactive.Div
        name="Compare title"
        style={{
          position: "absolute",
          top: 83,
          fontSize: 76,
          letterSpacing: "-.055em",
          fontWeight: 630,
        }}
      >
        Give the last shot <span style={{ color: lime }}>0.75s more.</span>
      </Interactive.Div>
      <div
        style={{
          position: "absolute",
          top: 214,
          width: 1440,
          height: 685,
          overflow: "hidden",
          scale: 1.17,
          transformOrigin: "top center",
          borderRadius: 30,
        }}
      >
        <Video
          name="Comparison at half speed"
          muted
          trimBefore={4}
          playbackRate={0.5}
          src={staticFile("split.mp4")}
          style={{ width: 1440, height: 900, marginTop: -106 }}
        />
      </div>
      <div
        style={{
          position: "absolute",
          bottom: 82,
          fontSize: 24,
          letterSpacing: 3,
          color: "#bdc4bb",
        }}
      >
        REPLAY / 0.5× SPEED
      </div>
    </AbsoluteFill>
  );
};

export const End = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        justifyContent: "center",
        alignItems: "center",
        background: ink,
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 26,
          scale: interpolate(frame, [0, 18], [0.82, 1], {
            easing: Easing.bezier(0.1, 0.85, 0.16, 1),
            extrapolateRight: "clamp",
          }),
        }}
      >
        <Mark />
        <Interactive.Div
          name="Brand"
          style={{ fontSize: 142, fontWeight: 670, letterSpacing: "-.068em" }}
        >
          AdPilot
        </Interactive.Div>
      </div>
      <Interactive.Div
        name="Closing line"
        style={{
          color: lime,
          fontSize: 52,
          letterSpacing: "-.04em",
          marginTop: 32,
          opacity: interpolate(frame, [12, 24], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
        }}
      >
        Find the edit worth testing.
      </Interactive.Div>
    </AbsoluteFill>
  );
};

const Demo = () => {
  const { fps } = useVideoConfig();
  return (
    <AbsoluteFill
      style={{
        background: "#101111",
        color: "#fafbf7",
        fontFamily: "Studio, Arial, sans-serif",
      }}
    >
      <Audio
        name="Original soundtrack"
        src={staticFile("score.mp3")}
        durationInFrames={48 * fps}
      />
      <Track name="AdPilot walkthrough">
        <Video
          name="Citrus Rush"
          muted
          src={staticFile("sola.mp4")}
          from={0}
          durationInFrames={2.5 * fps}
          style={{ width: 1920, height: 1080 }}
        />
        <Sequence
          name="The question"
          from={2.5 * fps}
          durationInFrames={3 * fps}
        >
          <Question />
        </Sequence>
        <Sequence
          name="Select a video"
          from={5.5 * fps}
          durationInFrames={3.5 * fps}
        >
          <Upload />
        </Sequence>
        <Sequence
          name="Analyze locally"
          from={9 * fps}
          durationInFrames={3.5 * fps}
        >
          <Copy
            step="02   /   ANALYZE"
            title={"48 frames.\n5 shots."}
            detail="MobileNet compares frames to spot cuts, even as the camera moves."
          />
          <Screen>
            <Video
              name="On-device analysis"
              muted
              trimBefore={8}
              src={staticFile("processing.mp4")}
              style={{ width: 1440, height: 900 }}
            />
          </Screen>
        </Sequence>
        <Sequence
          name="Play the reviewed ad"
          from={12.5 * fps}
          durationInFrames={7.5 * fps}
        >
          <Playback />
        </Sequence>
        <Sequence
          name="Inspect the alert"
          from={20 * fps}
          durationInFrames={4 * fps}
        >
          <Detail image="review.png" target="insight" />
          <div
            style={{
              position: "absolute",
              inset: "0 760px 0 0",
              background: "linear-gradient(90deg,#101111 52%,transparent)",
            }}
          />
          <Copy
            step="03   /   INSPECT"
            title={"Blink and\nit’s gone."}
            detail="AdPilot flags a short ending. Tap the timestamp to see why."
          />
        </Sequence>
        <Sequence
          name="Inspect closing frame"
          from={24 * fps}
          durationInFrames={4 * fps}
        >
          <Copy
            step="03   /   INSPECT"
            title={"Just 1.25s\nto read it."}
            detail="The shop button appears at 10.75s. The ad ends at 12s."
          />
          <Screen>
            <CanvasImage
              name="End card"
              src={staticFile("ending.png")}
              style={{ width: 1440, height: 900 }}
            />
            <Sequence name="Select test plan" from={53} layout="none">
              <Pointer x={1083} y={430} fromX={499} fromY={570} />
            </Sequence>
          </Screen>
        </Sequence>
        <Sequence
          name="Design a test"
          from={28 * fps}
          durationInFrames={4 * fps}
        >
          <Detail image="plan.png" target="test" />
          <div
            style={{
              position: "absolute",
              inset: "0 760px 0 0",
              background: "linear-gradient(90deg,#101111 52%,transparent)",
            }}
          />
          <Copy
            step="04   /   TEST"
            title={"Change\none thing."}
            detail="Keep spend and audience fixed. Test a longer hold on the offer."
          />
        </Sequence>
        <Sequence
          name="Preview the alternative"
          from={32 * fps}
          durationInFrames={6 * fps}
        >
          <Compare />
        </Sequence>
        <Sequence
          name="Export the review"
          from={38 * fps}
          durationInFrames={6 * fps}
        >
          <Detail image="plan.png" target="export" />
          <div
            style={{
              position: "absolute",
              inset: "0 760px 0 0",
              background: "linear-gradient(90deg,#101111 52%,transparent)",
            }}
          />
          <Copy
            step="05   /   EXPORT"
            title={"Send the\nbrief."}
            detail="Share the exact cut, the proposed edit and what to measure with your team."
          />
        </Sequence>
        <Sequence name="AdPilot" from={44 * fps} durationInFrames={4 * fps}>
          <End />
        </Sequence>
      </Track>
    </AbsoluteFill>
  );
};
