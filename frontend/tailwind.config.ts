import type { Config } from "tailwindcss";

const config: Config = {
  presets: [require("./theme.cjs")],
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
};

export default config;
