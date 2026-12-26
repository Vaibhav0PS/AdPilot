import { MyComposition } from "./Composition";
import { Composition } from "remotion";
import { Pitch } from "./Pitch";

export const RemotionRoot: React.FC = () => {
  return (
    <>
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
