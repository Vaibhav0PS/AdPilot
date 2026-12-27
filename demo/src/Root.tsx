import { MyComposition } from "./Composition";
import { Composition } from "remotion";
import { Pitch } from "./Pitch";
import { Iceberg } from "./film/Iceberg";
import { frames as icebergDuration } from "./film/paint";
import { Presentation } from "./Presentation";
import {
  CaseStudy,
  CaseIntro,
  Gallery,
  introFrames,
  lengthInFrames,
} from "./CaseStudy";

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Iceberg"
        component={Iceberg}
        width={2880}
        height={1620}
        fps={60}
        durationInFrames={icebergDuration}
      />
      <Composition
        id="LaunchDay"
        component={CaseStudy}
        width={2880}
        height={1620}
        fps={60}
        durationInFrames={lengthInFrames}
      />
      <Composition
        id="LaunchIntro"
        component={CaseIntro}
        width={2880}
        height={1620}
        fps={60}
        durationInFrames={introFrames}
      />
      <Composition
        id="Gallery"
        component={Gallery}
        width={2880}
        height={1620}
        fps={60}
        durationInFrames={205}
      />
      <Composition
        id="AdPilot3K"
        component={Presentation}
        width={2880}
        height={1620}
        durationInFrames={9720}
        fps={60}
      />
      <Composition
        id="HackathonPitch"
        component={Pitch}
        width={1920}
        height={1080}
        durationInFrames={4272}
        fps={24}
      />
      <MyComposition />
    </>
  );
};
