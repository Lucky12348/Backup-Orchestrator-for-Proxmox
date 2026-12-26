import type { TranslationDictionary } from "../../i18n";

/** Drawing of the style in Settings (docs/design/mockups-v1/reglages-styles.html). */
export function PhrasePreview({ t }: { t: TranslationDictionary }) {
  return (
    <span aria-hidden style={{ display: "flex", height: 164, overflow: "hidden", background: "#FFFFFF" }}>
      <span style={{ width: "60%", flex: "none", background: "#FFCB2E", color: "#1A1720", padding: "50px 14px 0", boxSizing: "border-box", fontSize: 25, fontWeight: 800, lineHeight: 1, letterSpacing: "-0.03em" }}>
        {t.settingsV2.styles.phrase.sample}
      </span>
      <span style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 17, padding: "30px 14px 0", boxSizing: "border-box" }}>
        {[100, 80, 92, 64, 100, 76, 88].map((width, index) => (
          <span key={index} style={{ flex: "none", height: 1.5, width: `${width}%`, background: "#BDB9C4" }} />
        ))}
      </span>
    </span>
  );
}
