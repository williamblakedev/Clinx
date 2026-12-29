/** The app's own colours, so its components look the same here. */
module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}", "../frontend/components/**/*.tsx"],
  theme: { extend: { colors: { brand: { 50: "#eef6ff", 500: "#2563eb", 600: "#1d4ed8", 700: "#1e40af" } } } },
};
