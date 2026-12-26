/** Drawing of the style in Settings (docs/design/mockups-v1/reglages-styles.html). */
export function ClassicPreview() {
  const box = { display: "flex", alignItems: "center", background: "#FFFFFF", border: "1px solid #E4E4E8", borderRadius: 5, boxSizing: "border-box" } as const;
  return (
    <span aria-hidden style={{ display: "flex", height: 164, overflow: "hidden", background: "#F7F7F8" }}>
      <span style={{ width: 52, background: "#FFFFFF", borderRight: "1px solid #E4E4E8" }}>
        <span style={{ display: "block", margin: "26px 6px 0", height: 12, borderRadius: 3, background: "#ECECEF" }} />
      </span>
      <span style={{ flex: 1, minWidth: 0, padding: "20px 14px", display: "grid", gridTemplateColumns: "1.6fr 1fr", gridTemplateRows: "70px 52px", gap: 8, alignContent: "start" }}>
        <span style={{ ...box, paddingLeft: 12 }}>
          <span style={{ width: 34, height: 34, borderRadius: "50%", border: "5px solid #B5862E", boxSizing: "border-box" }} />
        </span>
        <span style={box} />
        <span style={box} />
        <span style={box} />
      </span>
    </span>
  );
}
