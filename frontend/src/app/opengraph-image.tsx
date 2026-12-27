import { ImageResponse } from "next/og";

export const size = {
  width: 1200,
  height: 630,
};

export const contentType = "image/png";

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          alignItems: "flex-start",
          background: "#0D0F0E",
          color: "#EEF2EF",
          display: "flex",
          flexDirection: "column",
          height: "100%",
          justifyContent: "center",
          padding: "96px",
          width: "100%",
        }}
      >
        <div
          style={{
            color: "#39D98A",
            fontSize: 92,
            fontWeight: 700,
            letterSpacing: "-5px",
          }}
        >
          RepoLens
        </div>
        <div
          style={{
            color: "#A0AAA3",
            fontSize: 36,
            marginTop: 24,
          }}
        >
          Understand every layer of your codebase.
        </div>
      </div>
    ),
    size,
  );
}
