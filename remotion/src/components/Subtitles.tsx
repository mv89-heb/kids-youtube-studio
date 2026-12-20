import React from "react";

export const Subtitles: React.FC<{ text: string; visible: boolean }> = ({ text, visible }) => {
  if (!visible || !text.trim()) return null;

  return (
    <div
      dir="rtl"
      style={{
        position: "absolute",
        bottom: 44,
        left: 96,
        right: 96,
        display: "flex",
        justifyContent: "center",
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          background: "rgba(15, 23, 42, 0.72)",
          color: "#FFFDF5",
          padding: "14px 28px",
          borderRadius: 18,
          fontSize: 42,
          fontWeight: 700,
          fontFamily: "'Noto Sans Hebrew', 'Heebo', 'Segoe UI', Arial, sans-serif",
          lineHeight: 1.35,
          textAlign: "center",
          boxShadow: "0 8px 28px rgba(0,0,0,0.35)",
          border: "2px solid rgba(255,255,255,0.14)",
        }}
      >
        {text}
      </div>
    </div>
  );
};
