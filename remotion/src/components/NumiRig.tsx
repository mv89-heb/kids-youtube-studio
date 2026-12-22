import React, {useId} from "react";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";
import { CharacterAction, CharacterEmotion, LipSyncState } from "../types";
import { useWind } from "../hooks/useWind";

interface NumiRigProps {
  xRatio: number;
  action: CharacterAction;
  emotion: CharacterEmotion;
  lipSync: LipSyncState;
  windStrength: number;
  facingLeft?: boolean;
  reachStrength?: number;
  seated?: number;
  lookAtX?: number;
  speaker?: "numi" | "mom" | "dad" | "friend" | "narrator";
}

const PALETTES = {
  numi: {
    fur: "#D69E6A",
    furShadow: "#B67D4B",
    belly: "#FCEFD8",
    outline: "#6E4728",
    scarf: "#E86F52",
    scarfDark: "#B54A32",
    scale: 1.0,
  },
  mom: {
    fur: "#C79678",
    furShadow: "#A37458",
    belly: "#FFF1E2",
    outline: "#66402B",
    scarf: "#6EB38C",
    scarfDark: "#4B8666",
    scale: 1.15,
  },
  dad: {
    fur: "#B88456",
    furShadow: "#91623A",
    belly: "#F9E9CE",
    outline: "#5A381D",
    scarf: "#467D96",
    scarfDark: "#2E5A6E",
    scale: 1.2,
  },
  friend: {
    fur: "#E3B882",
    furShadow: "#C29660",
    belly: "#FFF7E6",
    outline: "#74502C",
    scarf: "#F0C34F",
    scarfDark: "#BF932C",
    scale: 0.96,
  },
};

export const NumiRig: React.FC<NumiRigProps> = ({
  xRatio,
  action,
  emotion,
  lipSync,
  windStrength,
  facingLeft = false,
  reachStrength = 0,
  seated = 0,
  lookAtX,
  speaker = "numi",
}) => {
  const frame = useCurrentFrame();
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const { fps } = useVideoConfig();
  const wind = useWind(windStrength);
  const t = frame / Math.max(1, fps);

  const pal = PALETTES[speaker === "narrator" ? "numi" : speaker] ?? PALETTES.numi;

  // Natural rhythmic breathing + organic blinking every ~3.6s
  const breathing = action === "breathe" ? 0.042 : 0.018;
  const breathScaleY = 1 + Math.sin(t * (action === "breathe" ? 1.65 : 2.8)) * breathing;
  const breathScaleX = 1 - Math.sin(t * 2.8) * 0.012;
  const blinkPhase = (t + 0.7) % 3.8;
  const isBlinking = emotion === "sleepy" || action === "sleep" || (blinkPhase > 3.58 && blinkPhase < 3.74);

  // Action-driven joint angles (degrees) & body offsets (px)
  let bodyBounceY = 0;
  let headTilt = Math.sin(t * 1.9) * 2.5;
  let leftShoulder = 14;
  let leftElbow = 8;
  let rightShoulder = -14;
  let rightElbow = -8;
  let leftHip = 0;
  let rightHip = 0;

  if (action === "walk") {
    const stride = Math.sin(t * 7.5);
    bodyBounceY = -Math.abs(stride) * 14;
    leftHip = stride * 24;
    rightHip = -stride * 24;
    leftShoulder = -stride * 26;
    rightShoulder = stride * 26;
    headTilt = stride * 3.5;
  } else if (action === "wave") {
    rightShoulder = -126 + Math.sin(t * 9.5) * 18;
    rightElbow = -24 + Math.sin(t * 9.5 - 0.5) * 14;
    headTilt = 5 + Math.sin(t * 3.2) * 2.5;
  } else if (action === "talk") {
    const g = lipSync === "wide" ? 24 : lipSync === "open" ? 20 : lipSync === "half" ? 11 : lipSync === "narrow" ? 7 : 4;
    leftShoulder = 16 + Math.sin(t * 5.2) * g;
    rightShoulder = -16 - Math.cos(t * 4.8) * g;
    leftElbow = 16;
    rightElbow = -16;
    headTilt = Math.sin(t * 3.0) * 4.5;
  } else if (action === "jump" || action === "celebrate") {
    const jumpSpring = spring({
      frame: frame % Math.max(12, Math.round(fps * 1.1)),
      fps,
      config: { damping: 10, stiffness: 160 },
    });
    bodyBounceY = -Math.sin(jumpSpring * Math.PI) * 68;
    leftShoulder = -135 + Math.sin(t * 8) * 12;
    rightShoulder = 135 - Math.sin(t * 8) * 12;
    leftHip = -12;
    rightHip = 12;
  } else if (action === "point") {
    rightShoulder = -82 + Math.sin(t * 4) * 5;
    rightElbow = -12;
    headTilt = -4;
  } else if (action === "reach") {
    const amount = Math.max(0, Math.min(1, reachStrength));
    // The rig is mirrored when facing left, so its right hand points toward the object.
    rightShoulder = -14 - 67 * amount;
    rightElbow = -8 - 9 * amount;
    headTilt = -7 * amount;
  } else if (action === "breathe") {
    leftShoulder = -38 + Math.sin(t * 2) * 5;
    rightShoulder = 38 - Math.sin(t * 2) * 5;
    leftElbow = -25;
    rightElbow = 25;
    headTilt = 5;
  } else if (action === "inspect") {
    headTilt = -9 + Math.sin(t * 2.1) * 2;
    leftShoulder = 10;
    rightShoulder = -10;
  } else if (action === "sleep" || action === "yawn") {
    headTilt = 12 + Math.sin(t * 1.1) * 2.5;
    leftShoulder = 22;
    rightShoulder = -22;
  }
  if (reachStrength > 0) {
    const amount = Math.max(0, Math.min(1, reachStrength));
    rightShoulder = rightShoulder * (1 - amount) - 88 * amount;
    rightElbow = rightElbow * (1 - amount) - 8 * amount;
    headTilt -= 7 * amount;
  }
  const seat = Math.max(0, Math.min(1, seated));
  leftHip += 65 * seat;
  rightHip -= 65 * seat;
  if (seat > 0 && action !== "breathe") {
    leftShoulder = leftShoulder * (1-seat) + 23*seat;
    rightShoulder = rightShoulder * (1-seat) - 23*seat;
  }

  // Secondary motion: ears & scarf tail follow head tilt + global wind
  const earSway = wind.angleDeg(7.5, 0.3) + headTilt * 0.45;
  const scarfSway = wind.angleDeg(12, 0.9);

  // Eyebrow angle by emotion
  const leftBrowRot =
    emotion === "curious" ? -12 : emotion === "sad" ? -16 : emotion === "excited" || emotion === "surprised" ? -10 : 0;
  const rightBrowRot =
    emotion === "curious" ? 4 : emotion === "sad" ? 16 : emotion === "excited" || emotion === "surprised" ? 10 : 0;

  const rootX = xRatio * 1920;
  const rootY = 918 + bodyBounceY + 42 * seat * pal.scale;
  const flipX = facingLeft ? -1 : 1;

  // Dynamic eye pupil tracking toward speaker or moving story object
  const rawGaze = lookAtX !== undefined ? Math.max(-1, Math.min(1, (lookAtX - xRatio) * 3.2)) : 0;
  const pupilShiftX = rawGaze * flipX * 5.5 + 2.5;
  const pupilShiftY = action === "inspect" || reachStrength > 0.2 ? 3.5 : emotion === "excited" ? -2.0 : 0;

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
    >
      <defs>
        <radialGradient id={`fur-${id}`} cx="32%" cy="22%" r="78%">
          <stop stopColor={pal.belly} stopOpacity={0.42}/>
          <stop offset=".42" stopColor={pal.fur}/>
          <stop offset="1" stopColor={pal.furShadow}/>
        </radialGradient>
      </defs>
      {/* ROOT JOINT */}
      <g transform={`translate(${rootX}, ${rootY}) scale(${flipX * pal.scale}, ${pal.scale})`}>
        {/* LEGS (hip -> knee -> foot) */}
        <g transform={`translate(-46, -90) rotate(${leftHip}, 0, 0)`}>
          <rect x={-22} y={0} width={44} height={66} rx={22} fill={pal.furShadow} stroke={pal.outline} strokeWidth={6} />
          <ellipse cx={4} cy={72} rx={32} ry={20} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
        </g>
        <g transform={`translate(46, -90) rotate(${rightHip}, 0, 0)`}>
          <rect x={-22} y={0} width={44} height={66} rx={22} fill={pal.furShadow} stroke={pal.outline} strokeWidth={6} />
          <ellipse cx={4} cy={72} rx={32} ry={20} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
        </g>

        {/* BODY (breathing squash & stretch) */}
        <g transform={`scale(${breathScaleX}, ${breathScaleY})`}>
          {/* LEFT ARM (shoulder -> elbow -> hand) */}
          <g opacity={action === "breathe" ? 0 : 1-seat} transform={`translate(-92, -238) rotate(${leftShoulder}, 0, 0)`}>
            <rect x={-20} y={0} width={40} height={74} rx={20} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
            <g transform={`translate(0, 62) rotate(${leftElbow}, 0, 0)`}>
              <rect x={-18} y={0} width={36} height={64} rx={18} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
              <circle cx={0} cy={62} r={20} fill={pal.belly} stroke={pal.outline} strokeWidth={5} />
            </g>
          </g>

          {/* RIGHT ARM (shoulder -> elbow -> hand) */}
          <g opacity={action === "breathe" ? 0 : 1-seat} transform={`translate(92, -238) rotate(${rightShoulder}, 0, 0)`}>
            <rect x={-20} y={0} width={40} height={74} rx={20} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
            <g transform={`translate(0, 62) rotate(${rightElbow}, 0, 0)`}>
              <rect x={-18} y={0} width={36} height={64} rx={18} fill={pal.fur} stroke={pal.outline} strokeWidth={6} />
              <circle cx={0} cy={62} r={20} fill={pal.belly} stroke={pal.outline} strokeWidth={5} />
            </g>
          </g>

          {/* TORSO + CREAM BELLY */}
          <ellipse cx={0} cy={-172} rx={speaker === "dad" ? 116 : 108} ry={116} fill={`url(#fur-${id})`} stroke={pal.outline} strokeWidth={7} />
          <ellipse cx={0} cy={-162} rx={68} ry={82} fill={pal.belly} />
          {(seat > 0 || action === "breathe") && <g opacity={action === "breathe" ? 1 : seat}>
            {[-1,1].map(side => {
              const handY = action === "breathe" ? -155 + Math.sin(t*1.65)*5 : -88;
              const handX = side * (action === "breathe" ? 30 : 65);
              const arm = `M${side*91},-231 Q${side*110},-165 ${handX},${handY}`;
              return <g key={side}>
                <path d={arm} fill="none" stroke={pal.outline} strokeWidth={43} strokeLinecap="round"/>
                <path d={arm} fill="none" stroke={pal.fur} strokeWidth={33} strokeLinecap="round"/>
                <circle cx={handX} cy={handY} r={21} fill={pal.belly} stroke={pal.outline} strokeWidth={5}/>
              </g>;
            })}
          </g>}

          {/* WIND-REACTIVE SCARF */}
          {(speaker === "numi" || speaker === "narrator" || speaker === "friend") && <g>
          <rect
            x={-84}
            y={-282}
            width={168}
            height={40}
            rx={20}
            fill={pal.scarf}
            stroke={pal.scarfDark}
            strokeWidth={6}
          />
          <g transform={`translate(48, -252) rotate(${scarfSway}, 0, 0)`}>
            <rect x={-22} y={0} width={44} height={96} rx={14} fill={pal.scarf} stroke={pal.scarfDark} strokeWidth={6} />
            <circle cx={0} cy={26} r={6} fill="#FFF7E8" />
            <circle cx={-6} cy={52} r={6} fill="#FFF7E8" />
            <circle cx={5} cy={76} r={6} fill="#FFF7E8" />
          </g>
          </g>}
          {speaker === "dad" && <g transform="translate(0 -260)" fill={pal.scarf} stroke={pal.scarfDark} strokeWidth={5}>
            <path d="M0 0 L-42 -20 L-42 20 Z M0 0 L42 -20 L42 20 Z"/><circle r={11}/>
          </g>}
          {speaker === "mom" && <g transform="translate(0 -258)">
            <path d="M-70 0 Q0 23 70 0" fill="none" stroke={pal.scarf} strokeWidth={18} strokeLinecap="round"/>
            <circle cy={16} r={12} fill="#E9B952" stroke={pal.outline} strokeWidth={3}/>
          </g>}

          {/* HEAD GROUP (neck pivot) */}
          <g transform={`translate(0, -285) rotate(${headTilt}, 0, 0)`}>
            {/* EARS with spring & wind secondary motion */}
            <g transform={`translate(-86, -158) rotate(${-14 + earSway}, 12, 32)`}>
              <circle cx={0} cy={0} r={42} fill={pal.fur} stroke={pal.outline} strokeWidth={7} />
              <circle cx={0} cy={2} r={22} fill={pal.belly} />
            </g>
            <g transform={`translate(86, -158) rotate(${14 + earSway}, -12, 32)`}>
              <circle cx={0} cy={0} r={42} fill={pal.fur} stroke={pal.outline} strokeWidth={7} />
              <circle cx={0} cy={2} r={22} fill={pal.belly} />
            </g>

            {/* HEAD SHAPE */}
            <ellipse cx={0} cy={-86} rx={speaker === "dad" ? 126 : speaker === "friend" ? 110 : 118}
              ry={speaker === "mom" ? 114 : 108} fill={`url(#fur-${id})`} stroke={pal.outline} strokeWidth={7} />
            {speaker === "mom" && <path d="M-92,-145 Q-68,-205 -8,-188 Q-40,-155 -92,-145" fill={pal.furShadow} stroke={pal.outline} strokeWidth={4}/>}
            {speaker === "friend" && <g transform="translate(0 -185) rotate(-12)">
              <ellipse rx={65} ry={22} fill="#6589BA" stroke="#36577F" strokeWidth={5}/>
              <circle cy={-22} r={9} fill="#E7B34D"/>
            </g>}
            {/* Soft muzzle */}
            <ellipse cx={0} cy={-54} rx={56} ry={40} fill={pal.belly} />
            {/* Rosy cheeks */}
            <ellipse cx={-74} cy={-64} rx={22} ry={13} fill="#F29B95" opacity={0.55} />
            <ellipse cx={74} cy={-64} rx={22} ry={13} fill="#F29B95" opacity={0.55} />

            {/* EYEBROWS */}
            <path
              d="M-68,-132 Q-46,-144 -24,-132"
              fill="none"
              stroke={pal.outline}
              strokeWidth={7}
              strokeLinecap="round"
              transform={`rotate(${leftBrowRot}, -46, -136)`}
            />
            <path
              d="M24,-132 Q46,-144 68,-132"
              fill="none"
              stroke={pal.outline}
              strokeWidth={7}
              strokeLinecap="round"
              transform={`rotate(${rightBrowRot}, 46, -136)`}
            />

            {/* EYES */}
            {[-46, 46].map((ex, i) =>
              isBlinking ? (
                <path
                  key={i}
                  d={`M${ex - 18},-96 Q${ex},-82 ${ex + 18},-96`}
                  fill="none"
                  stroke={pal.outline}
                  strokeWidth={7}
                  strokeLinecap="round"
                />
              ) : (
                <g key={i}>
                  <circle cx={ex} cy={-98} r={20} fill="#FFFFFF" stroke={pal.outline} strokeWidth={5} />
                  <circle cx={ex + pupilShiftX} cy={-97 + pupilShiftY} r={11} fill="#3B2414" />
                  <circle cx={ex + pupilShiftX - 4} cy={-103 + pupilShiftY} r={5} fill="#FFFFFF" />
                </g>
              )
            )}
            {speaker === "dad" && <g fill="none" stroke="#425361" strokeWidth={6}>
              <rect x={-73} y={-122} width={56} height={47} rx={17}/>
              <rect x={17} y={-122} width={56} height={47} rx={17}/>
              <path d="M-17,-104 Q0,-113 17,-104"/>
            </g>}

            {/* CUTE BEAR NOSE */}
            <ellipse cx={0} cy={-66} rx={18} ry={12} fill={pal.outline} />
            <ellipse cx={-5} cy={-70} rx={5} ry={3} fill="#FFFFFF" opacity={0.5} />

            {/* 5-STATE LIP-SYNC MOUTH (closed / narrow / half / open / wide) */}
            {action === "yawn" || lipSync === "wide" ? (
              <g>
                <ellipse cx={0} cy={-35} rx={25} ry={21} fill="#A93F47" stroke={pal.outline} strokeWidth={5} />
                <ellipse cx={0} cy={-23} rx={14} ry={8} fill="#F2949B" />
              </g>
            ) : lipSync === "open" ? (
              <g>
                <ellipse cx={0} cy={-36} rx={21} ry={17} fill="#B84B52" stroke={pal.outline} strokeWidth={5} />
                <ellipse cx={0} cy={-26} rx={12} ry={7} fill="#F08D94" />
              </g>
            ) : lipSync === "half" ? (
              <ellipse cx={0} cy={-38} rx={16} ry={10} fill="#B84B52" stroke={pal.outline} strokeWidth={5} />
            ) : lipSync === "narrow" ? (
              <ellipse cx={0} cy={-39} rx={11} ry={6} fill="#B84B52" stroke={pal.outline} strokeWidth={4.5} />
            ) : emotion === "sad" ? (
              <path
                d="M-20,-32 Q0,-46 20,-32"
                fill="none"
                stroke={pal.outline}
                strokeWidth={6}
                strokeLinecap="round"
              />
            ) : (
              <path
                d="M-24,-42 Q0,-22 24,-42"
                fill="none"
                stroke={pal.outline}
                strokeWidth={6}
                strokeLinecap="round"
              />
            )}

            {/* EXPRESSIVE BROADCAST EMOTION ACCENTS */}
            {(emotion === "excited" || action === "celebrate") && (
              <g opacity={0.75 + 0.25 * Math.sin(t * 7.5)}>
                <path
                  d="M-128,-178 L-122,-164 L-108,-158 L-122,-152 L-128,-138 L-134,-152 L-148,-158 L-134,-164 Z"
                  fill="#FFE066"
                  stroke="#D97706"
                  strokeWidth={2.5}
                />
                <path
                  d="M126,-168 L131,-157 L142,-152 L131,-147 L126,-136 L121,-147 L110,-152 L121,-157 Z"
                  fill="#FFE066"
                  stroke="#D97706"
                  strokeWidth={2.5}
                />
              </g>
            )}
            {emotion === "surprised" && (
              <g transform={`translate(115, ${-175 - Math.sin(t * 6) * 5})`}>
                <rect x={-5} y={-24} width={10} height={24} rx={5} fill="#FBBF24" stroke={pal.outline} strokeWidth={3} />
                <circle cx={0} cy={12} r={6} fill="#FBBF24" stroke={pal.outline} strokeWidth={3} />
              </g>
            )}

            {/* SLEEPING 'Zzz' BUBBLES */}
            {action === "sleep" && (
              <g opacity={0.85}>
                {[0, 1, 2].map((k) => {
                  const rise = ((t * 36 + k * 42) % 120);
                  return (
                    <text
                      key={k}
                      x={96 + k * 24}
                      y={-155 - rise}
                      fontSize={24 + k * 6}
                      fontWeight={700}
                      fill="#FFF6D6"
                      opacity={Math.max(0, 1 - rise / 120)}
                    >
                      Z
                    </text>
                  );
                })}
              </g>
            )}
          </g>
        </g>
      </g>
    </svg>
  );
};
