const FRESH = "#8FE3C0";
const MIDDLE = "#2E6F5E";
const OLD = "#6A4C17";
const ROWS = [
  [FRESH, MIDDLE, OLD],
  [FRESH, null, OLD],
  [FRESH, MIDDLE, null],
  [FRESH, MIDDLE, OLD],
  [null, null, null],
];

/** Drawing of the style in Settings (docs/design/mockups-v1/reglages-styles.html). */
export function MatrixPreview() {
  return (
    <span aria-hidden style={{ display: "flex", height: 164, overflow: "hidden", background: "#0E1A1B" }}>
      <span style={{ width: 52, flex: "none", background: "#152526" }}>
        <span style={{ display: "block", marginTop: 26, height: 14, background: FRESH }} />
      </span>
      <span style={{ flex: 1, minWidth: 0, display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gridAutoRows: 17, gap: 5, padding: "26px 16px 0 60px", boxSizing: "border-box" }}>
        {ROWS.flat().map((color, index) => (
          <span key={index} style={color ? { background: color } : { border: "1px dashed #6B8280" }} />
        ))}
      </span>
    </span>
  );
}
