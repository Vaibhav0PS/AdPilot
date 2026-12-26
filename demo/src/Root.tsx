import { MyComposition } from "./Composition";
import { Composition } from "remotion";
import { Pitch } from "./Pitch";
import { Presentation } from "./Presentation";

export const RemotionRoot: React.FC = () => {
  return (
    <>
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
