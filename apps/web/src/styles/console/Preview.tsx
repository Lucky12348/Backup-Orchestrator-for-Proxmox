/** Drawing of the style in Settings: header, tree, tables. */
export function ConsolePreview() {
  const line = (width: string, color = "#C3CAD0") => <span style={{ display: "block", width, height: 5, background: color }} />;
  const row = (color: string, width: string) => (
    <span style={{ display: "flex", alignItems: "center", gap: 7, height: 15, borderBottom: "1px solid #E1E5E8" }}>
      <span style={{ width: 7, height: 7, borderRadius: 4, background: color }} />
      {line(width)}
    </span>
  );
  return (
    <span aria-hidden style={{ display: "flex", flexDirection: "column", height: 164, overflow: "hidden", background: "#FFFFFF" }}>
      <span style={{ display: "flex", alignItems: "center", justifyContent: "space-between", height: 22, padding: "0 9px", background: "#22303C" }}>
        {line("22px", "#FFFFFF")}
        <span style={{ width: 46, height: 11, borderRadius: 2, background: "#1A66B3" }} />
      </span>
      <span style={{ display: "flex", flex: 1, minHeight: 0 }}>
        <span style={{ width: 66, padding: "9px 8px", display: "flex", flexDirection: "column", gap: 8, background: "#F4F5F6", borderRight: "1px solid #CFD4D8" }}>
          {line("34px", "#7C8790")}
          {line("44px")}
          {line("38px")}
          {line("30px", "#7C8790")}
          {line("42px")}
        </span>
        <span style={{ flex: 1, padding: "9px 11px", display: "flex", flexDirection: "column" }}>
          {line("70px", "#22303C")}
          <span style={{ height: 6 }} />
          {row("#C9302C", "72%")}
          {row("#2E8540", "58%")}
          {row("#2E8540", "66%")}
          {row("#2E8540", "50%")}
          {row("#2E8540", "62%")}
        </span>
      </span>
      <span style={{ height: 30, padding: "8px 9px", borderTop: "2px solid #CFD4D8", boxSizing: "border-box" }}>{line("60%")}</span>
    </span>
  );
}
