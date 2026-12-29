/** The app's own look, so its components match here. */
module.exports = {
  presets: [require("../frontend/theme.cjs")],
  content: ["./index.html", "./src/**/*.{ts,tsx}", "../frontend/components/**/*.tsx"],
};
