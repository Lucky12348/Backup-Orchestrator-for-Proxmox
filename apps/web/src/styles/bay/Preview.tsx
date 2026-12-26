/** Drawing of the style in Settings (docs/design/mockups-v1/reglages-styles.html). */
export function BayPreview() {
  const disk = (width: number, height: number, free: string, used: string, at: number) => (
    <span style={{ display: "block", width, height, background: `linear-gradient(${free} ${at}%, ${used} ${at}%)`, borderRadius: "5px 5px 0 0" }} />
  );
  return (
    <span aria-hidden style={{ display: "flex", height: 164, overflow: "hidden", background: "#E3E8E9" }}>
      <span style={{ width: 52, background: "#C9D2D4" }}>
        <span style={{ display: "block", margin: "26px 7px 0", height: 12, borderRadius: 2, background: "#14191C" }} />
      </span>
      <span style={{ flex: 1, minWidth: 0, padding: "18px 14px 0", display: "flex", gap: 12, alignItems: "flex-end", height: 118, boxSizing: "border-box" }}>
        <span style={{ width: 66, height: 100, flex: "none", background: "#14191C", borderRadius: "6px 6px 0 0", padding: "12px 9px 0", boxSizing: "border-box" }}>
          <span style={{ display: "block", height: "100%", background: "linear-gradient(#2C70C2 58%, #174C8F 58%)", borderRadius: "5px 5px 0 0" }} />
        </span>
        <span style={{ flex: 1, minWidth: 0, display: "flex", gap: 8, alignItems: "flex-end", borderBottom: "4px solid #A3B0B3" }}>
          {disk(48, 88, "#1F7F58", "#125A3C", 62)}
          {disk(48, 64, "#F0B429", "#D99A0B", 70)}
        </span>
      </span>
      <span style={{ width: 62, background: "#F1F4F4", borderLeft: "1px solid #B3BFC1" }} />
    </span>
  );
}
