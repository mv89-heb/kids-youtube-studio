import React from "react";
import { BackgroundKind, SceneEnvironment } from "../types";
import { useWind } from "../hooks/useWind";

export const MidgroundParallax: React.FC<{
  background: BackgroundKind;
  environment: SceneEnvironment;
}> = ({ background, environment }) => {
  const wind = useWind(environment.wind_strength);
  const isIndoor = background === "bedroom_window" || background === "cozy_living_room";

  const treeSway1 = wind.angleDeg(6.5, 0.2);
  const treeSway2 = wind.angleDeg(5.2, 1.4);
  const bushSway = wind.angleDeg(4.0, 2.1);

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
    >
      {/* Distant rolling pastel hills */}
      <ellipse cx={460} cy={760} rx={820} ry={290} fill="#9FD38C" />
      <ellipse cx={1460} cy={740} rx={860} ry={310} fill="#88C478" />

      {/* Swaying trees driven by global useWind */}
      <g transform={`translate(300, 610) rotate(${treeSway1}, 0, 120)`}>
        <rect x={-16} y={20} width={32} height={110} rx={10} fill="#9C6F4C" />
        <ellipse cx={0} cy={-10} rx={86} ry={78} fill="#6EB36B" stroke="#4D874B" strokeWidth={5} />
        <ellipse cx={-30} cy={-26} rx={36} ry={28} fill="#89C982" opacity={0.65} />
      </g>

      <g transform={`translate(1580, 585) rotate(${treeSway2}, 0, 130)`}>
        <rect x={-18} y={22} width={36} height={125} rx={12} fill="#9C6F4C" />
        <ellipse cx={0} cy={-18} rx={96} ry={88} fill="#63A864" stroke="#467E47" strokeWidth={5} />
        <ellipse cx={-34} cy={-36} rx={40} ry={30} fill="#82C27D" opacity={0.6} />
      </g>

      {/* Outdoor foreground meadow + warm garden path */}
      {!isIndoor && (
        <g>
          <rect x={0} y={715} width={1920} height={365} fill="#8FD076" />
          {background === "garden_path" && (
            <polygon points="760,715 1160,715 1440,1080 480,1080" fill="#EFE0B9" />
          )}
          {/* Cozy wooden fence */}
          <g opacity={0.92}>
            {Array.from({ length: 18 }, (_, i) => (
              <rect
                key={i}
                x={30 + i * 106}
                y={605}
                width={66}
                height={128}
                rx={14}
                fill="#E8C99B"
                stroke="#B58E5B"
                strokeWidth={5}
              />
            ))}
            <rect x={0} y={648} width={1920} height={22} fill="#DBB782" />
          </g>
          {/* Swaying foreground grass tufts */}
          {[140, 420, 1480, 1760].map((gx, i) => (
            <g key={i} transform={`translate(${gx}, 980) rotate(${bushSway * (i % 2 === 0 ? 1 : -1)}, 0, 20)`}>
              <ellipse cx={0} cy={0} rx={48} ry={24} fill="#72B862" />
              <ellipse cx={-28} cy={8} rx={34} ry={18} fill="#83C771" />
            </g>
          ))}
        </g>
      )}
    </svg>
  );
};
