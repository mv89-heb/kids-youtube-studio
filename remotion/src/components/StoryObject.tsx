import React, {useId} from "react";
import {StoryObject as StorySpec} from "../types";

const clamp = (n: number) => Math.max(0, Math.min(1, n));
export const storyProgress = (progress: number, start: number, end: number) => {
  const t = clamp((progress - start) / Math.max(0.01, end - start));
  return t * t * (3 - 2 * t);
};

const colors = ["#E96C50", "#E9AD38", "#58A994", "#628AC3", "#BE79A7", "#E88946"];
const dark = (hex: string, k = 0.72) => {
  const n = parseInt(hex.slice(1), 16);
  return `rgb(${Math.round((n >> 16) * k)},${Math.round(((n >> 8) & 255) * k)},${Math.round((n & 255) * k)})`;
};

const Block: React.FC<{x: number; y: number; angle: number; color: string}> = ({x,y,angle,color}) => (
  <g transform={`translate(${x} ${y}) rotate(${angle})`}>
    <path d="M-34,-32 L-18,-45 L49,-45 L34,-32 Z" fill={color} stroke={dark(color)} strokeWidth={2}/>
    <path d="M34,-32 L49,-45 L49,20 L34,33 Z" fill={dark(color)} stroke={dark(color)} strokeWidth={2}/>
    <rect x={-34} y={-32} width={68} height={65} rx={5} fill={color} stroke={dark(color)} strokeWidth={3}/>
    <path d="M-25,-22 H23" stroke="#fff" opacity={0.34} strokeWidth={4} strokeLinecap="round"/>
  </g>
);

export const StoryObject: React.FC<{spec?: StorySpec; progress: number}> = ({spec, progress}) => {
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  if (!spec || spec.kind === "none") return null;
  const p = storyProgress(progress, spec.start ?? 0.15, spec.end ?? 0.8);
  const x = clamp(spec.x ?? 0.5) * 1920;
  const falling = spec.motion === "fall" || (spec.state_from === "stacked" && spec.state_to === "scattered");
  const building = spec.motion === "build" || (spec.state_from === "scattered" && spec.state_to === "stacked");
  const stack = falling ? p : building ? 1 - p : spec.state_from === "scattered" ? 1 : 0;
  const opening = spec.motion === "close" ? 1 - p : spec.motion === "open" ? p : spec.state_from === "open" ? 1 : 0;
  const anticipation = falling ? clamp((progress - Math.max(0, spec.start - 0.12)) / Math.max(0.01, Math.min(0.12, spec.start))) : 0;
  const wobble = anticipation < 1 ? Math.sin(anticipation * Math.PI * 4) * anticipation * 4 : 0;
  return (
    <svg viewBox="0 0 1920 1080" style={{position:"absolute", inset:0, width:"100%", height:"100%", pointerEvents:"none"}}>
      <defs>
        <radialGradient id={`ball-${id}`} cx="32%" cy="26%" r="75%">
          <stop stopColor="#FFF1AC"/><stop offset=".42" stopColor="#F5964D"/><stop offset="1" stopColor="#C4483F"/>
        </radialGradient>
        <linearGradient id={`leaf-${id}`} x2="1" y2="1"><stop stopColor="#8FCB70"/><stop offset="1" stopColor="#287C58"/></linearGradient>
      </defs>
      <g transform={`translate(${x} 920)`}>
        <ellipse cx={0} cy={2} rx={spec.kind === "blocks" ? 105 + stack * 100 : 100} ry={17} fill="#382416" opacity={0.22}/>
        {spec.kind === "blocks" && <g transform={`rotate(${wobble})`}>{colors.map((color, i) => {
          const local = building ? clamp(p * 1.65 - i * 0.13) : clamp((stack * 1.55) - (5 - i) * 0.105);
          const eased = local * local * (3 - 2 * local);
          const targetX = [-133, 113, -79, 162, -177, 65][i];
          const groundY = -33;
          const y = building
            ? groundY * (1-eased) + (-34-i*65) * eased - Math.sin(eased*Math.PI)*65
            : (-34-i*65) * (1-eased) + groundY * eased - Math.sin(eased*Math.PI)*34;
          const dx = building ? targetX * (1-eased) : targetX * eased;
          const rotation = [-18,14,22,-13,28,-20][i] * (building ? 1-eased : eased);
          const place = spec.motion === "place" && i === 5 ? (1-p) * 155 : 0;
          return <Block key={i} x={dx} y={y-place} angle={rotation} color={color}/>;
        })}</g>}
        {spec.kind === "ball" && <g transform={`translate(${spec.motion === "roll" ? (p-.5)*190 : 0} -63) rotate(${spec.motion === "roll" ? p*170 : 0})`}>
          <circle r={63} fill={`url(#ball-${id})`} stroke="#A94E3B" strokeWidth={4}/>
          <path d="M-50,-38 Q0,-8 50,38 M-53,34 Q0,10 53,-34" fill="none" stroke="#FFF1BD" strokeWidth={7} opacity={0.85}/>
        </g>}
        {spec.kind === "book" && <g transform="translate(0 -18)">
          <path d="M-105,-15 L0,-38 L105,-15 L0,9 Z" fill="#467C91" stroke="#315B70" strokeWidth={5}/>
          <path d={`M-94,-20 Q-45,${-48-opening*55} 0,-37 Q45,${-48-opening*55} 94,-20 L0,3 Z`} fill="#FFF1CE" stroke="#B99970" strokeWidth={3}/>
          <path d={`M0,-37 Q-45,${-46-opening*44} -85,-23 M0,-37 Q45,${-46-opening*44} 85,-23`} fill="none" stroke="#C3A579" strokeWidth={3}/>
        </g>}
        {spec.kind === "puzzle" && <g transform="translate(0 -30)">
          <path d="M-105,-18 L0,-44 L105,-18 L0,12 Z" fill="#B88752" stroke="#795336" strokeWidth={5}/>
          {[-1,0,1].map((i) => <g key={i} transform={`translate(${i*55} ${i === 1 ? -8 - Math.sin(p*Math.PI)*48 : -17})`}>
            <path d="M-27,0 L0,-14 L27,0 L0,14 Z" fill={colors[i+2]} stroke={dark(colors[i+2])} strokeWidth={3}/>
            <circle cy={-5} r={5} fill={colors[i+2]}/>
          </g>)}
        </g>}
        {spec.kind === "plant" && <g>
          <path d="M-49,-75 L49,-75 L35,-8 Q0,7 -35,-8 Z" fill="#C9744E" stroke="#8F4936" strokeWidth={5}/>
          <ellipse cy={-75} rx={52} ry={12} fill="#704530"/>
          <path d={`M0,-78 Q-8,-125 0,${-155-(spec.motion === "water" ? p*35 : 20)}`} fill="none" stroke="#398052" strokeWidth={9}/>
          {[-1,1].map((s) => <ellipse key={s} cx={s*27} cy={-135} rx={32} ry={15} transform={`rotate(${s*-35} ${s*27} -135)`} fill={`url(#leaf-${id})`}/>)}
          {spec.motion === "water" && [0,1,2].map(i => <ellipse key={i} cx={-18+i*18} cy={-210+((p*120+i*27)%100)} rx={5} ry={9} fill="#65BDE3" opacity={Math.sin(p*Math.PI)}/>)}
        </g>}
        {spec.kind === "cup" && <g>
          <path d="M42,-72 Q100,-82 86,-40 Q78,-22 43,-29" fill="none" stroke="#528E9E" strokeWidth={12}/>
          <path d="M-48,-79 H48 L39,-14 Q0,7 -39,-14 Z" fill="#82C5C8" stroke="#528E9E" strokeWidth={5}/>
          <ellipse cy={-79} rx={48} ry={12} fill="#487B84"/>
        </g>}
      </g>
    </svg>
  );
};
