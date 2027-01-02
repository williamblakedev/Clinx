/**
 * One look for the app and the demo, taken from williamblake.dev: warm black, bone, and a single amber.
 * Amber (`signal`) only ever means "a person should look here", so buttons and links are bone.
 * The report itself stays black on white paper.
 */
const wide = (width, weight) => ({
  fontFamily: "'Archivo Variable', 'Archivo Stand-in', system-ui, sans-serif",
  fontVariationSettings: `"wdth" ${width}`,
  fontWeight: weight,
});

module.exports = {
  theme: {
    extend: {
      colors: {
        bg: "#0b0a08",
        raise: "#13110e",
        field: "#1d1a16",
        ink: { DEFAULT: "#ece6da", 2: "#b3ac9f", 3: "#8f897d" },
        signal: { DEFAULT: "#ff7a2e", hot: "#ffc89a" },
        stop: { DEFAULT: "#ff8f9b" },
        ok: { DEFAULT: "#a5cfae" },
        rule: { DEFAULT: "rgba(236, 230, 218, 0.14)", strong: "rgba(236, 230, 218, 0.34)" },
      },
      fontFamily: {
        sans: ["'Archivo Variable'", "'Archivo Stand-in'", "system-ui", "sans-serif"],
        serif: ["'Newsreader Variable'", "Georgia", "serif"],
        mono: ["'JetBrains Mono Variable'", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [
    ({ addBase, addComponents }) => {
      addBase({
        ":root": { colorScheme: "dark" },
        body: { backgroundColor: "#0b0a08", color: "#ece6da", "-webkit-font-smoothing": "antialiased" },
        "::selection": { backgroundColor: "rgba(255, 122, 46, 0.32)", color: "#fff" },
        ":focus-visible:not([tabindex='-1'])": { outline: "2px solid #ece6da", outlineOffset: "2px" },
      });
      addComponents({
        ".display": { ...wide(118, 760), letterSpacing: "-0.035em", lineHeight: "0.95" },
        ".heading": { ...wide(112, 700), letterSpacing: "-0.02em", lineHeight: "1.2" },
        ".label": { ...wide(108, 600), fontSize: "0.75rem", letterSpacing: "0.12em", textTransform: "uppercase" },
        ".prose-body": { fontFamily: "'Newsreader Variable', Georgia, serif", fontSize: "1.125rem", lineHeight: "1.55", color: "#b3ac9f" },
        ".btn": {
          display: "inline-flex", alignItems: "center", justifyContent: "center", minHeight: "2.5rem", padding: "0.4rem 1rem",
          fontSize: "0.875rem", fontWeight: "650", color: "#0b0a08", backgroundColor: "#ece6da", border: "1px solid #ece6da", borderRadius: "2px",
          "&:hover:not(:disabled)": { backgroundColor: "#fff" },
          "&:disabled": { opacity: "0.45", cursor: "not-allowed" },
        },
        ".btn-quiet": {
          display: "inline-flex", alignItems: "center", justifyContent: "center", minHeight: "2.25rem", padding: "0.25rem 0.75rem",
          fontSize: "0.8125rem", fontWeight: "550", color: "#ece6da", border: "1px solid rgba(236, 230, 218, 0.34)", borderRadius: "2px",
          "&:hover:not(:disabled)": { borderColor: "#ece6da" },
          "&:disabled": { opacity: "0.45", cursor: "not-allowed" },
        },
        ".link": {
          color: "#ece6da", textDecoration: "underline", textDecorationColor: "rgba(236, 230, 218, 0.4)", textDecorationThickness: "1px", textUnderlineOffset: "0.22em",
          "&:hover:not(:disabled)": { textDecorationColor: "#ece6da" },
          "&:disabled": { opacity: "0.45", cursor: "not-allowed" },
        },
        ".rows": {
          width: "100%", fontSize: "0.9375rem", textAlign: "left", borderBottom: "1px solid rgba(236, 230, 218, 0.14)",
          "& th": { padding: "0.5rem 1.5rem 0.5rem 0", fontSize: "0.8125rem", fontWeight: "500", color: "#8f897d", verticalAlign: "bottom" },
          "& td": { padding: "0.8rem 1.5rem 0.8rem 0", borderTop: "1px solid rgba(236, 230, 218, 0.14)", verticalAlign: "baseline", fontVariantNumeric: "tabular-nums" },
          "& th:last-child, & td:last-child": { paddingRight: "0" },
        },
        ".input": {
          width: "100%", padding: "0.375rem 0.625rem", fontSize: "0.875rem", color: "#ece6da", backgroundColor: "#1d1a16",
          border: "1px solid rgba(236, 230, 218, 0.2)", borderRadius: "2px",
          "&:focus": { outline: "none", borderColor: "#ece6da", boxShadow: "0 0 0 1px #ece6da" },
          "&:disabled": { color: "#8f897d" },
          "&::placeholder": { color: "#8f897d" },
        },
      });
    },
  ],
};
